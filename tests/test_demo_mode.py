import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import seed_demo
from database import engine
from demo_mode import DEMO_EMAIL
from main import app, validate_production_settings
from tests.test_auth_registration import create_organization, create_user, session_for

PASSWORD = "local-demo-test-password"
ORIGIN = "https://frontend.example"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.setenv("DATABASE_URL", "postgresql://crm@managed.example/clientflow")
    monkeypatch.setenv("FRONTEND_URL", ORIGIN)
    monkeypatch.setenv("FRONTEND_ORIGINS", ORIGIN)
    monkeypatch.setattr("main.origins", [ORIGIN])
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)
    monkeypatch.setattr(sys, "argv", ["seed_demo"])
    seed_demo.main()

    with TestClient(app, base_url=ORIGIN) as test_client:
        yield test_client


def test_demo_login_uses_secure_session_and_reads_sample_data(demo):
    assert demo.get("/dashboard").status_code == 401
    assert demo.post("/auth/demo-login", headers={"Origin": "https://outside.example"}).status_code == 403
    assert demo.post("/auth/login", json={"email": DEMO_EMAIL, "password": "wrong"}).status_code == 401
    response = demo.post("/auth/demo-login", headers={"Origin": ORIGIN})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=lax"))
    assert demo.get("/auth/me").json()["email"] == DEMO_EMAIL
    assert demo.get("/dashboard").json()["counts"]["clients"] == 2
    assert len(demo.get("/users").json()) == 3
    assert len(demo.get("/orders?archived=true").json()) == 1
    assert demo.post("/auth/logout").status_code == 200
    assert demo.get("/auth/me").status_code == 401
    assert demo.post("/auth/login", json={"email": DEMO_EMAIL, "password": PASSWORD}).status_code == 200


def test_demo_blocks_credential_and_workspace_changes(demo):
    assert demo.post("/auth/demo-login").is_success
    user = demo.get("/auth/me").json()
    company = demo.get("/client_companies").json()[0]
    order = demo.get("/orders").json()[0]
    organization = user["organization_id"]

    operations = [
        ("POST", "/auth/register"),
        ("POST", "/auth/register/resend"),
        ("POST", "/auth/register/confirm"),
        ("POST", "/auth/password-reset/request"),
        ("POST", "/auth/password-reset/confirm"),
        ("POST", "/auth/password/change"),
        ("POST", "/auth/email-change/request"),
        ("POST", "/auth/email-change/confirm"),
        ("GET", "/auth/email-change/availability"),
        ("POST", "/auth/logout-all"),
        ("PATCH", "/users/me"),
        ("DELETE", "/users/me"),
        ("PUT", "/users/me/avatar"),
        ("PATCH", "/users/me/preferences"),
        ("DELETE", f"/users/{user['id']}"),
        ("POST", "/invitations"),
        ("POST", "/invitations/unused-link/accept"),
        ("GET", "/invitations/unused-link"),
        ("DELETE", f"/organizations/{organization}"),
        ("POST", f"/organizations/{organization}/transfer"),
        ("POST", "/client_companies"),
        ("DELETE", f"/client_companies/{company['id']}"),
        ("POST", "/orders"),
        ("DELETE", f"/orders/{order['id']}"),
        ("PATCH", f"/orders/{order['id']}"),
        ("POST", "/notifications/read-all"),
    ]
    for method, path in operations:
        response = demo.request(method, path, json={})
        assert response.status_code == 403, (method, path)
        assert response.json()["detail"] == "Unavailable in demo mode"

    assert demo.get(f"/client_companies/{company['id']}").json() == company
    assert demo.get(f"/orders/{order['id']}").json() == order
    assert demo.get("/auth/me").json()["email"] == DEMO_EMAIL
    assert demo.post("/auth/login", json={"email": DEMO_EMAIL, "password": PASSWORD}).is_success


def test_demo_rejects_non_demo_account_and_existing_session(demo):
    organization = create_organization("Separate workspace")
    other_id = create_user(email="other@example.com", organization_id=organization, role="Owner")
    assert demo.post("/auth/login", json={"email": "other@example.com", "password": "Password123!"}).status_code == 401
    demo.cookies.set("session_token", session_for(other_id))
    assert demo.get("/auth/me").status_code == 401


def test_ordinary_production_requires_smtp(monkeypatch, client):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    with pytest.raises(RuntimeError, match="Production SMTP requires SMTP_HOST and SMTP_FROM"):
        validate_production_settings()

    assert client.post("/auth/demo-login").status_code == 404


def test_seeder_preserves_existing_workspace(demo):
    with pytest.raises(Exception, match="requires an empty ClientFlow database"):
        seed_demo.main()

    with engine.connect() as connection:
        assert connection.scalar(text("SELECT COUNT(*) FROM users")) == 3
        assert connection.scalar(text("SELECT COUNT(*) FROM orders")) == 4
