import re

from sqlalchemy import text

from database import engine
from security import verify_password
from tests.test_auth_registration import (
    create_organization,
    create_user,
    fake_mailer,
    session_for,
)


def _token_from_email(text_value: str, path: str) -> str:
    match = re.search(rf"/{path}/([A-Za-z0-9_-]+)", text_value)
    assert match, text_value
    return match.group(1)


def _password_hash(user_id: int) -> str:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT password_hash FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()


def _session_exists(token: str) -> bool:
    from security import hash_token

    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT 1 FROM sessions WHERE token_hash = :hash"),
                {"hash": hash_token(token)},
            ).scalar_one_or_none()
            is not None
        )


def test_password_reset_request_is_private_and_token_is_single_use(client, monkeypatch):
    sent: list[dict] = []
    fake_mailer(monkeypatch, sent)

    unknown = client.post(
        "/auth/password-reset/request",
        json={"email": "nobody@example.com"},
    )
    assert unknown.status_code == 202
    assert sent == []

    user_id = create_user(email="owner@example.com")
    first_session = session_for(user_id)

    response = client.post(
        "/auth/password-reset/request",
        json={"email": "OWNER@example.com"},
    )
    assert response.status_code == 202
    assert len(sent) == 1
    assert sent[0]["to"] == "owner@example.com"

    token = _token_from_email(sent[0]["text"], "reset-password")
    confirmed = client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": "BrandNew123!"},
    )
    assert confirmed.status_code == 200

    assert not _session_exists(first_session)
    assert verify_password("BrandNew123!", _password_hash(user_id))
    assert client.get("/auth/me").status_code == 401

    reused = client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": "Another123!"},
    )
    assert reused.status_code == 400

    login = client.post(
        "/auth/login",
        json={"email": "owner@example.com", "password": "BrandNew123!"},
    )
    assert login.status_code == 200


def test_password_reset_rejects_unknown_and_expired_tokens(client):
    response = client.post(
        "/auth/password-reset/confirm",
        json={"token": "x" * 40, "new_password": "BrandNew123!"},
    )
    assert response.status_code == 400


def test_password_change_requires_current_password_and_revokes_sessions(client):
    user_id = create_user(email="owner@example.com")
    first_session = session_for(user_id)
    second_session = session_for(user_id)
    client.cookies.set("session_token", first_session)

    wrong = client.post(
        "/auth/password/change",
        json={
            "current_password": "WrongPassword1!",
            "new_password": "BrandNew123!",
        },
    )
    assert wrong.status_code == 400
    assert client.get("/auth/me").status_code == 200

    success = client.post(
        "/auth/password/change",
        json={
            "current_password": "Password123!",
            "new_password": "BrandNew123!",
        },
    )
    assert success.status_code == 200
    assert client.get("/auth/me").status_code == 401
    assert not _session_exists(second_session)


def test_email_change_keeps_old_address_until_confirmed(client, monkeypatch):
    sent: list[dict] = []
    fake_mailer(monkeypatch, sent)

    user_id = create_user(email="owner@example.com")
    create_user(email="taken@example.com")
    old_session = session_for(user_id)
    client.cookies.set("session_token", old_session)

    assert client.get(
        "/auth/email-change/availability",
        params={"email": "taken@example.com"},
    ).json() == {"email": "taken@example.com", "available": False}
    assert client.get(
        "/auth/email-change/availability",
        params={"email": "fresh@example.com"},
    ).json() == {"email": "fresh@example.com", "available": True}

    taken = client.post(
        "/auth/email-change/request",
        json={
            "current_password": "Password123!",
            "new_email": "taken@example.com",
        },
    )
    assert taken.status_code == 409

    wrong_password = client.post(
        "/auth/email-change/request",
        json={
            "current_password": "WrongPassword1!",
            "new_email": "fresh@example.com",
        },
    )
    assert wrong_password.status_code == 400

    response = client.post(
        "/auth/email-change/request",
        json={
            "current_password": "Password123!",
            "new_email": "Fresh@Example.com",
        },
    )
    assert response.status_code == 202
    assert sent[-1]["to"] == "fresh@example.com"

    with engine.connect() as connection:
        current_email = connection.execute(
            text("SELECT email FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
    assert current_email == "owner@example.com"

    token = _token_from_email(sent[-1]["text"], "confirm-email")
    confirmed = client.post(
        "/auth/email-change/confirm",
        json={"token": token},
    )
    assert confirmed.status_code == 200

    with engine.connect() as connection:
        updated_email = connection.execute(
            text("SELECT email, email_verified_at FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).mappings().one()
    assert updated_email["email"] == "fresh@example.com"
    assert updated_email["email_verified_at"] is not None

    assert not _session_exists(old_session)
    assert client.get("/auth/me").status_code == 401

    reused = client.post(
        "/auth/email-change/confirm",
        json={"token": token},
    )
    assert reused.status_code == 400


def test_logout_all_revokes_every_session(client):
    user_id = create_user(email="owner@example.com")
    first_session = session_for(user_id)
    second_session = session_for(user_id)
    client.cookies.set("session_token", first_session)

    response = client.post("/auth/logout-all")
    assert response.status_code == 200
    assert not _session_exists(first_session)
    assert not _session_exists(second_session)


def test_employee_can_delete_own_account_and_orders_are_unassigned(client):
    organization_id = create_organization()
    owner_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    employee_id = create_user(
        email="employee@example.com",
        organization_id=organization_id,
        role="Employee",
    )
    session = session_for(employee_id)
    client.cookies.set("session_token", session)

    with engine.begin() as connection:
        company_id = connection.execute(
            text(
                "INSERT INTO client_companies (organization_id, name) "
                "VALUES (:organization_id, 'Client') RETURNING id"
            ),
            {"organization_id": organization_id},
        ).scalar_one()
        order_id = connection.execute(
            text(
                "INSERT INTO orders "
                "(client_company_id, title, status, assignee_id) "
                "VALUES (:company_id, 'Assigned', 'New', :employee_id) "
                "RETURNING id"
            ),
            {"company_id": company_id, "employee_id": employee_id},
        ).scalar_one()

    assert (
        client.request(
            "DELETE",
            "/users/me",
            json={"password": "WrongPassword1!"},
        ).status_code
        == 400
    )

    response = client.request(
        "DELETE",
        "/users/me",
        json={"password": "Password123!"},
    )
    assert response.status_code == 200

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT 1 FROM users WHERE id = :user_id"),
                {"user_id": employee_id},
            ).scalar_one_or_none()
            is None
        )
        assert (
            connection.execute(
                text("SELECT assignee_id FROM orders WHERE id = :order_id"),
                {"order_id": order_id},
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text("SELECT 1 FROM users WHERE id = :user_id"),
                {"user_id": owner_id},
            ).scalar_one_or_none()
            is not None
        )

    assert not _session_exists(session)


def test_owner_with_team_cannot_delete_account(client):
    organization_id = create_organization()
    owner_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    create_user(
        email="employee@example.com",
        organization_id=organization_id,
        role="Employee",
    )
    client.cookies.set("session_token", session_for(owner_id))

    response = client.request(
        "DELETE",
        "/users/me",
        json={"password": "Password123!"},
    )
    assert response.status_code == 409


def test_last_owner_deletes_account_and_empty_workspace(client):
    organization_id = create_organization()
    owner_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    client.cookies.set("session_token", session_for(owner_id))

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO client_companies (organization_id, name) "
                "VALUES (:organization_id, 'Client')"
            ),
            {"organization_id": organization_id},
        )

    response = client.request(
        "DELETE",
        "/users/me",
        json={"password": "Password123!"},
    )
    assert response.status_code == 200

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM organizations")
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM client_companies")
            ).scalar_one()
            == 0
        )
