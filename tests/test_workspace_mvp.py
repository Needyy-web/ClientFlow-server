from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from main import app, SensitiveAccessLogFilter
from tests.test_auth_registration import create_organization, create_user, session_for, fake_mailer, token_from_email


def authenticate(client, email, org, role="Owner"):
    user_id = create_user(email=email, organization_id=org, role=role)
    client.cookies.set("session_token", session_for(user_id))
    return user_id


def create_company(client, name):
    response = client.post("/client_companies", json={"name": name})
    assert response.status_code == 200, response.json()
    return response.json()["id"]


def create_order(client, company_id, **data):
    response = client.post("/orders", json={"client_company_id": company_id, "title": "Website", **data})
    assert response.status_code == 200, response.json()
    return response.json()["id"]


def test_company_validation_edit_and_linked_order_conflict(client):
    authenticate(client, "one@example.com", create_organization())
    assert client.post("/client_companies", json={"name": "  "}).status_code == 422
    assert client.post("/client_companies", json={"name": "Client", "email": "invalid"}).status_code == 422
    assert client.post("/client_companies", json={"name": "Client", "phone": "invalid"}).status_code == 422
    company_id = create_company(client, "  Client  ")
    url = f"/client_companies/{company_id}"
    response = client.patch(url, json={"phone": "+7 (999) 123-45-67", "email": "test@example.com", "notes": "Brief"})
    assert response.status_code == 200
    assert response.json()["name"] == "Client"
    assert client.patch(url, json={"name": None}).status_code == 422
    assert client.patch(url, json={"notes": None}).json()["notes"] is None
    assert client.get(url).json()["email"] == "test@example.com"

    order_id = create_order(client, company_id)
    assert client.patch(f"/orders/{order_id}", json={"is_archived": True}).status_code == 200
    assert client.delete(url).status_code == 409
    assert client.get(url).status_code == 200
    unused = create_company(client, "No orders")
    assert client.delete(f"/client_companies/{unused}").status_code == 200


def test_two_organizations_cannot_access_or_attach_foreign_data(client):
    org_a = create_organization("A")
    org_b = create_organization("B")
    first = authenticate(client, "one@example.com", org_a)
    company_a = create_company(client, "Private client A")
    order_a = create_order(client, company_a, assignee_id=first)
    authenticate(client, "two@example.com", org_b)
    company_b = create_company(client, "Private client B")
    for family, identifier in [("client_companies", company_a), ("orders", order_a)]:
        route = f"/{family}/{identifier}"
        assert client.get(route).status_code == 404
        assert client.delete(route).status_code == 404
        payload = {"name": "Change"} if family == "client_companies" else {"is_archived": True}
        assert client.patch(route, json=payload).status_code == 404
    assert client.post("/orders", json={"client_company_id": company_a, "title": "Order"}).status_code == 404
    assert client.post("/orders", json={"client_company_id": company_b, "title": "Order", "assignee_id": first}).status_code == 404
    order_b = create_order(client, company_b)
    assert client.patch(f"/orders/{order_b}", json={"assignee_id": first}).status_code == 404
    assert client.patch(f"/orders/{order_b}", json={"client_company_id": company_a}).status_code == 404
    assert [order["id"] for order in client.get("/orders").json()] == [order_b]
    assert [company["id"] for company in client.get("/client_companies").json()] == [company_b]
    assert [order["id"] for order in client.get("/dashboard").json()["recent_orders"]] == [order_b]


def test_dashboard_counts_and_archive_permissions(client):
    org = create_organization()
    owner = authenticate(client, "owner@example.com", org)
    company = create_company(client, "Client")
    yesterday = str(datetime.now(UTC).date() - timedelta(days=1))
    today = str(datetime.now(UTC).date())
    assigned = create_order(client, company, assignee_id=owner, due_date=yesterday)
    create_order(client, company, status="In Progress", due_date=today)
    create_order(client, company, status="Completed", due_date=yesterday)
    create_order(client, company, status="Cancelled", due_date=yesterday)
    archived = create_order(client, company, due_date=yesterday)
    assert client.delete(f"/orders/{archived}").status_code == 409
    assert client.patch(f"/orders/{archived}", json={"is_archived": True}).status_code == 200
    summary = client.get("/dashboard").json()
    assert summary["counts"] == {
        "clients": 1, "active_orders": 2, "in_progress_orders": 1,
        "completed_orders": 1, "overdue_orders": 1, "archived_orders": 1, "employees": 1,
    }
    assert [row["id"] for row in summary["assigned_orders"]] == [assigned]
    assert archived not in [row["id"] for row in summary["recent_orders"]]

    authenticate(client, "employee@example.com", org, "Employee")
    assert client.delete(f"/orders/{archived}").status_code == 403
    assert client.patch(f"/orders/{archived}", json={"is_archived": False}).status_code == 200
    assert client.get("/orders?archived=true").json() == []
    assert client.patch(f"/orders/{archived}", json={"is_archived": True}).status_code == 200
    client.cookies.set("session_token", session_for(owner))
    assert client.delete(f"/orders/{archived}").status_code == 200
    assert client.get(f"/orders/{archived}").status_code == 404


def test_untrusted_browser_origin_and_private_response_headers(client):
    authenticate(client, "owner@example.com", create_organization())
    response = client.post("/client_companies", json={"name": "Blocked"}, headers={"Origin": "https://untrusted.example"})
    assert response.status_code == 403
    assert client.get("/client_companies").json() == []
    assert client.post("/client_companies", json={"name": "Allowed"}, headers={"Origin": "http://localhost:3000"}).status_code == 200
    for route in ("/dashboard", "/settings", "/notifications", "/users/me/preferences"):
        response = client.get(route)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
    assert SensitiveAccessLogFilter._redact("/invitations/abc/accept?email=alice") == "/invitations/[redacted]/accept"
    assert SensitiveAccessLogFilter._redact("/auth/email-change/availability?email=alice") == "/auth/email-change/availability"


def test_concurrent_ownership_transfer_keeps_one_owner(client):
    org = create_organization()
    owner = authenticate(client, "owner@example.com", org)
    candidates = [create_user(email=f"member-{i}@example.com", organization_id=org, role="Employee") for i in range(2)]
    token = session_for(owner)

    def transfer(candidate):
        worker = TestClient(app, cookies={"session_token": token})
        return worker.post(f"/organizations/{org}/transfer", json={
            "user_id": candidate,
            "previous_owner_role": "Admin",
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(transfer, candidates))
    assert sorted(result.status_code for result in results) in ([200, 403], [200, 409])
    assert sum(member["role"] == "Owner" for member in client.get("/users").json()) == 1


def test_registration_confirmation_retries_with_original_password(client, monkeypatch):
    sent = []
    fake_mailer(monkeypatch, sent)
    email = "member@example.com"
    response = client.post("/auth/register", json={"email": email, "name": "Member", "password": "Temporary123!", "language": "en"})
    assert response.status_code == 202
    assert sent[0]["subject"] == "Confirm your ClientFlow email"
    token = token_from_email(sent[0]["text"])
    assert client.post("/auth/register/confirm", json={"token": token, "password": "Mistyped123!"}).status_code == 400
    assert client.get("/auth/me").status_code == 401
    assert client.post("/auth/register/confirm", json={"token": token, "password": "Temporary123!"}).status_code == 200
    assert client.post("/auth/register/confirm", json={"token": token, "password": "Temporary123!"}).status_code == 400


def test_readiness_checks_postgresql(client):
    assert client.get("/health/ready").json() == {"status": "ready"}


def test_concurrent_invitation_creates_one_employee(client, monkeypatch):
    monkeypatch.setattr("routers.invitations.send_email", lambda **_: None)
    org = create_organization()
    authenticate(client, "owner@example.com", org)
    invite = client.post("/invitations", json={"email": "invited@example.com"})
    assert invite.status_code == 200
    token = invite.json()["token"]

    def accept(_):
        with TestClient(app) as worker:
            return worker.post(f"/invitations/{token}/accept", json={
                "name": "Employee",
                "password": "TestPassword123!",
                "language": "en",
            }).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(accept, range(2))) == [200, 404]
    members = client.get("/users").json()
    invited_users = [member for member in members if member["email"] == "invited@example.com"]
    assert len(invited_users) == 1
    assert invited_users[0]["role"] == "Employee"
    assert invited_users[0]["organization_joined_at"] is not None


def test_avatar_validation_uses_decoded_format(client):
    from io import BytesIO

    from PIL import Image

    authenticate(client, "owner@example.com", create_organization())
    data = BytesIO()
    Image.new("RGB", (16, 16)).save(data, format="GIF")
    response = client.put(
        "/users/me/avatar", files={"file": ("avatar.png", data.getvalue(), "image/png")},
    )
    assert response.status_code == 400
    assert client.get("/users/me/avatar").status_code == 404


def test_invalid_registration_payload_does_not_echo_password(client):
    secret = "x" * 130
    response = client.post("/auth/register", json={
        "name": "Member", "email": "member@example.com", "password": secret,
    })
    assert response.status_code == 422
    assert secret not in response.text


def test_production_cookie_cannot_be_downgraded(client, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    create_user(email="owner@example.com")
    response = client.post("/auth/login", json={"email": "owner@example.com", "password": "Password123!"})
    cookie = response.headers["set-cookie"]
    assert response.status_code == 200
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
