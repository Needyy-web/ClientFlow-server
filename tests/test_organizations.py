from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import text

from database import engine
from main import app
from tests.test_auth_registration import create_organization, create_user, session_for


def test_create_organization_and_dashboard(client):
    user_id = create_user(email="owner@example.com", verified=True)
    client.cookies.set("session_token", session_for(user_id))

    response = client.post("/organizations", json={"name": "Aurora"})
    assert response.status_code == 201
    organization_id = response.json()["id"]

    me = client.get("/auth/me")
    assert me.json()["organization_id"] == organization_id
    assert me.json()["role"] == "Owner"

    with engine.begin() as connection:
        company_id = connection.execute(
            text(
                "INSERT INTO client_companies (organization_id, name) "
                "VALUES (:organization_id, 'Client') RETURNING id"
            ),
            {"organization_id": organization_id},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO orders (client_company_id, title, status) "
                "VALUES (:company_id, 'Order', 'New')"
            ),
            {"company_id": company_id},
        )

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    payload = dashboard.json()
    assert payload["counts"]["clients"] == 1
    assert payload["counts"]["active_orders"] == 1
    assert payload["counts"]["employees"] == 1
    assert payload["recent_orders"][0]["title"] == "Order"


def test_user_without_organization_is_blocked_from_workspace(client):
    user_id = create_user(email="owner@example.com", verified=True)
    client.cookies.set("session_token", session_for(user_id))

    assert client.get("/dashboard").status_code == 403
    assert client.get("/client_companies").status_code == 403
    assert client.get("/orders").status_code == 403
    assert client.get("/users").status_code == 403


def test_second_organization_is_rejected(client):
    user_id = create_user(email="owner@example.com", verified=True)
    client.cookies.set("session_token", session_for(user_id))

    assert client.post("/organizations", json={"name": "One"}).status_code == 201
    assert client.post("/organizations", json={"name": "Two"}).status_code == 409


def test_concurrent_organization_creation_creates_only_one(client):
    user_id = create_user(email="owner@example.com", verified=True)
    token = session_for(user_id)

    def create(name: str) -> int:
        with TestClient(app) as worker:
            worker.cookies.set("session_token", token)
            return worker.post("/organizations", json={"name": name}).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = sorted(executor.map(create, ["One", "Two"]))

    assert statuses == [201, 409]

    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT COUNT(*) FROM organizations")
        ).scalar_one()
        memberships = connection.execute(
            text(
                "SELECT organization_id, role FROM users WHERE id = :user_id"
            ),
            {"user_id": user_id},
        ).mappings().one()
    assert rows == 1
    assert memberships["organization_id"] is not None
    assert memberships["role"] == "Owner"


def test_legacy_combined_registration_is_removed(client):
    response = client.post(
        "/organizations/register",
        json={
            "organization_name": "Legacy",
            "owner_name": "Owner",
            "email": "legacy@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code in {404, 405}
