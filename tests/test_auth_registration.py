import re
from datetime import datetime, timedelta

from sqlalchemy import text

from database import engine
from security import create_session, hash_password, hash_token


def fake_mailer(monkeypatch, sent: list[dict]):
    def fake_send_email(*, to, subject, text):
        sent.append({"to": to, "subject": subject, "text": text})

    monkeypatch.setattr("routers.auth.send_email", fake_send_email)


def token_from_email(text: str) -> str:
    match = re.search(r"/verify-email/([A-Za-z0-9_-]+)", text)
    assert match, text
    return match.group(1)


def create_user(
    *,
    email: str,
    name: str = "Test User",
    organization_id: int | None = None,
    role: str | None = None,
    verified: bool = True,
    password: str = "Password123!",
) -> int:
    with engine.begin() as connection:
        return connection.execute(
            text(
                "INSERT INTO users "
                "(name, email, password_hash, organization_id, role, email_verified_at) "
                "VALUES (:name, :email, :password_hash, :organization_id, :role, "
                ":verified_at) RETURNING id"
            ),
            {
                "name": name,
                "email": email,
                "password_hash": hash_password(password),
                "organization_id": organization_id,
                "role": role,
                "verified_at": datetime.now() if verified else None,
            },
        ).scalar_one()


def create_organization(name: str = "Test Org") -> int:
    with engine.begin() as connection:
        return connection.execute(
            text("INSERT INTO organizations (name) VALUES (:name) RETURNING id"),
            {"name": name},
        ).scalar_one()


def session_for(user_id: int) -> str:
    with engine.begin() as connection:
        return create_session(connection, user_id)


def test_registration_verification_and_single_use(client, monkeypatch):
    sent: list[dict] = []
    fake_mailer(monkeypatch, sent)

    response = client.post(
        "/auth/register",
        json={
            "name": "Alice",
            "email": "Alice@Example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 202
    assert len(sent) == 1
    assert sent[0]["to"] == "alice@example.com"

    login = client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "Password123!"},
    )
    assert login.status_code == 403

    token = token_from_email(sent[0]["text"])
    confirmed = client.post("/auth/register/confirm", json={"token": token, "password": "Password123!"})
    assert confirmed.status_code == 200

    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email_verified_at"] is not None

    reused = client.post("/auth/register/confirm", json={"token": token, "password": "Password123!"})
    assert reused.status_code == 400


def test_duplicate_registration_does_not_create_second_user(client, monkeypatch):
    sent: list[dict] = []
    fake_mailer(monkeypatch, sent)

    payload = {
        "name": "Alice",
        "email": "alice@example.com",
        "password": "Password123!",
    }
    assert client.post("/auth/register", json=payload).status_code == 202
    token = token_from_email(sent[0]["text"])
    assert (
        client.post("/auth/register/confirm", json={"token": token, "password": "Password123!"}).status_code
        == 200
    )

    second = client.post("/auth/register", json=payload)
    assert second.status_code == 202
    assert len(sent) == 1

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM users WHERE email = :email"),
                {"email": "alice@example.com"},
            ).scalar_one()
            == 1
        )


def test_resend_only_for_unverified_user(client, monkeypatch):
    sent: list[dict] = []
    fake_mailer(monkeypatch, sent)

    client.post(
        "/auth/register",
        json={
            "name": "Alice",
            "email": "alice@example.com",
            "password": "Password123!",
        },
    )
    first_token = token_from_email(sent[0]["text"])

    assert (
        client.post(
            "/auth/register/resend",
            json={"email": "alice@example.com"},
        ).status_code
        == 202
    )
    second_token = token_from_email(sent[1]["text"])
    assert first_token != second_token

    # The previous token was invalidated by issuing a new one.
    assert (
        client.post(
            "/auth/register/confirm",
            json={"token": first_token, "password": "Password123!"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/auth/register/confirm",
            json={"token": second_token, "password": "Password123!"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/auth/register/resend",
            json={"email": "alice@example.com"},
        ).status_code
        == 202
    )
    assert len(sent) == 2


def test_invitation_accept_marks_email_verified(client):
    organization_id = create_organization()
    raw_token = "invitation-token-value"
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO invitations "
                "(organization_id, email, role, token_hash, expires_at) "
                "VALUES (:organization_id, :email, 'Employee', :token_hash, :expires_at)"
            ),
            {
                "organization_id": organization_id,
                "email": "employee@example.com",
                "token_hash": hash_token(raw_token),
                "expires_at": datetime.now() + timedelta(days=1),
            },
        )

    response = client.post(
        f"/invitations/{raw_token}/accept",
        json={"name": "Employee", "password": "Password123!"},
    )
    assert response.status_code == 200

    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email_verified_at"] is not None
    assert me.json()["organization_id"] == organization_id


def test_existing_verified_user_can_join_invitation(client):
    organization_id = create_organization()
    user_id = create_user(email="employee@example.com", verified=True)
    raw_token = "join-token-value"
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO invitations "
                "(organization_id, email, role, token_hash, expires_at) "
                "VALUES (:organization_id, :email, 'Employee', :token_hash, :expires_at)"
            ),
            {
                "organization_id": organization_id,
                "email": "employee@example.com",
                "token_hash": hash_token(raw_token),
                "expires_at": datetime.now() + timedelta(days=1),
            },
        )

    client.cookies.set("session_token", session_for(user_id))
    response = client.post(f"/invitations/{raw_token}/join")
    assert response.status_code == 200

    me = client.get("/auth/me")
    assert me.json()["organization_id"] == organization_id
    assert me.json()["role"] == "Employee"


def test_join_rejects_mismatched_email(client):
    organization_id = create_organization()
    user_id = create_user(email="other@example.com", verified=True)
    raw_token = "join-token-mismatch"
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO invitations "
                "(organization_id, email, role, token_hash, expires_at) "
                "VALUES (:organization_id, :email, 'Employee', :token_hash, :expires_at)"
            ),
            {
                "organization_id": organization_id,
                "email": "employee@example.com",
                "token_hash": hash_token(raw_token),
                "expires_at": datetime.now() + timedelta(days=1),
            },
        )

    client.cookies.set("session_token", session_for(user_id))
    assert client.post(f"/invitations/{raw_token}/join").status_code == 403
