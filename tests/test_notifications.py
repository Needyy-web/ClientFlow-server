from sqlalchemy import text

from database import engine
from tests.test_auth_registration import (
    create_organization,
    create_user,
    session_for,
)


def _company(organization_id: int) -> int:
    with engine.begin() as connection:
        return connection.execute(
            text(
                "INSERT INTO client_companies (organization_id, name) "
                "VALUES (:organization_id, 'Client') RETURNING id"
            ),
            {"organization_id": organization_id},
        ).scalar_one()


def test_assignment_creates_in_app_and_email_notifications(client, monkeypatch):
    sent: list[dict] = []

    def fake_send_email(*, to, subject, text):
        sent.append({"to": to, "subject": subject, "text": text})

    monkeypatch.setattr("notifications_service.send_email", fake_send_email)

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
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET language = 'en' WHERE id = :user_id"),
            {"user_id": employee_id},
        )
    company_id = _company(organization_id)

    client.cookies.set("session_token", session_for(owner_id))
    created = client.post(
        "/orders",
        json={
            "client_company_id": company_id,
            "title": "Website redesign",
            "status": "New",
            "assignee_id": employee_id,
        },
    )
    assert created.status_code == 200
    order_id = created.json()["id"]

    assert len(sent) == 1
    assert sent[0]["to"] == "employee@example.com"
    assert sent[0]["subject"] == "New order assigned to you in ClientFlow"
    assert f"/orders/{order_id}" in sent[0]["text"]

    client.cookies.set("session_token", session_for(employee_id))
    notifications = client.get("/notifications")
    assert notifications.status_code == 200
    payload = notifications.json()
    assert len(payload) == 1
    assert payload[0]["type"] == "order_assigned"
    assert payload[0]["order_id"] == order_id
    assert payload[0]["title"] == "New order assigned"
    assert payload[0]["read_at"] is None

    assert client.get("/notifications/unread-count").json() == {"count": 1}

    marked = client.post(f"/notifications/{payload[0]['id']}/read")
    assert marked.status_code == 200
    assert client.get("/notifications/unread-count").json() == {"count": 0}

    # Unknown ids and other users' notifications are indistinguishable.
    assert client.post("/notifications/999999/read").status_code == 404


def test_disabled_preferences_suppress_assignment_notifications(client, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(
        "notifications_service.send_email",
        lambda **kwargs: sent.append(kwargs),
    )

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
    company_id = _company(organization_id)

    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE users SET notify_email = FALSE, notify_in_app = FALSE "
                "WHERE id = :user_id"
            ),
            {"user_id": employee_id},
        )

    client.cookies.set("session_token", session_for(owner_id))
    response = client.post(
        "/orders",
        json={
            "client_company_id": company_id,
            "title": "Silent order",
            "status": "New",
            "assignee_id": employee_id,
        },
    )
    assert response.status_code == 200
    assert sent == []

    client.cookies.set("session_token", session_for(employee_id))
    assert client.get("/notifications").json() == []


def test_assignment_to_self_does_not_notify(client, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(
        "notifications_service.send_email",
        lambda **kwargs: sent.append(kwargs),
    )

    organization_id = create_organization()
    owner_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    company_id = _company(organization_id)

    client.cookies.set("session_token", session_for(owner_id))
    response = client.post(
        "/orders",
        json={
            "client_company_id": company_id,
            "title": "Self assigned",
            "status": "New",
            "assignee_id": owner_id,
        },
    )
    assert response.status_code == 200
    assert sent == []
    assert client.get("/notifications").json() == []


def test_reassignment_notifies_new_assignee_only(client, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(
        "notifications_service.send_email",
        lambda **kwargs: sent.append(kwargs),
    )

    organization_id = create_organization()
    owner_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    first_id = create_user(
        email="first@example.com",
        organization_id=organization_id,
        role="Employee",
    )
    second_id = create_user(
        email="second@example.com",
        organization_id=organization_id,
        role="Employee",
    )
    company_id = _company(organization_id)

    client.cookies.set("session_token", session_for(owner_id))
    created = client.post(
        "/orders",
        json={
            "client_company_id": company_id,
            "title": "Move me",
            "status": "New",
            "assignee_id": first_id,
        },
    )
    assert created.status_code == 200
    order_id = created.json()["id"]
    sent.clear()

    patched = client.patch(
        f"/orders/{order_id}",
        json={"assignee_id": second_id},
    )
    assert patched.status_code == 200
    assert len(sent) == 1
    assert sent[0]["to"] == "second@example.com"

    # Re-saving the same assignee must not spam the inbox.
    client.patch(f"/orders/{order_id}", json={"assignee_id": second_id})
    assert len(sent) == 1
