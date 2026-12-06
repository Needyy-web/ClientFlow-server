from sqlalchemy import text

from database import engine
from organization_cleanup import purge_expired_organizations
from tests.test_auth_registration import (
    create_organization,
    create_user,
    session_for,
)


def _roles(organization_id: int) -> dict[str, int]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT role, COUNT(*) AS count FROM users "
                "WHERE organization_id = :organization_id GROUP BY role"
            ),
            {"organization_id": organization_id},
        ).mappings().all()
    return {row["role"]: row["count"] for row in rows}


def test_ownership_transfer_requires_owner_and_same_organization(client):
    organization_id = create_organization()
    other_organization_id = create_organization("Other")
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
    outsider_id = create_user(
        email="outsider@example.com",
        organization_id=other_organization_id,
        role="Employee",
    )

    client.cookies.set("session_token", session_for(employee_id))
    assert (
        client.post(
            f"/organizations/{organization_id}/transfer",
            json={"user_id": employee_id, "previous_owner_role": "Employee"},
        ).status_code
        == 403
    )

    client.cookies.set("session_token", session_for(owner_id))
    assert (
        client.post(
            f"/organizations/{organization_id}/transfer",
            json={"user_id": owner_id, "previous_owner_role": "Admin"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/organizations/{organization_id}/transfer",
            json={"user_id": outsider_id, "previous_owner_role": "Admin"},
        ).status_code
        == 404
    )

    transferred = client.post(
        f"/organizations/{organization_id}/transfer",
        json={"user_id": employee_id, "previous_owner_role": "Admin"},
    )
    assert transferred.status_code == 200
    assert transferred.json()["new_owner_id"] == employee_id

    with engine.connect() as connection:
        new_owner = connection.execute(
            text("SELECT role FROM users WHERE id = :user_id"),
            {"user_id": employee_id},
        ).scalar_one()
        previous_owner = connection.execute(
            text("SELECT role FROM users WHERE id = :user_id"),
            {"user_id": owner_id},
        ).scalar_one()

    assert new_owner == "Owner"
    assert previous_owner == "Admin"
    assert _roles(organization_id) == {"Admin": 1, "Owner": 1}


def test_admin_cannot_transfer_ownership(client):
    organization_id = create_organization()
    create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    admin_id = create_user(
        email="admin@example.com",
        organization_id=organization_id,
        role="Admin",
    )
    employee_id = create_user(
        email="employee@example.com",
        organization_id=organization_id,
        role="Employee",
    )

    client.cookies.set("session_token", session_for(admin_id))
    response = client.post(
        f"/organizations/{organization_id}/transfer",
        json={"user_id": employee_id, "previous_owner_role": "Employee"},
    )
    assert response.status_code == 403


def test_deferred_organization_deletion_and_cancellation(client):
    organization_id = create_organization()
    owner_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    admin_id = create_user(
        email="admin@example.com",
        organization_id=organization_id,
        role="Admin",
    )

    client.cookies.set("session_token", session_for(admin_id))
    assert client.delete(f"/organizations/{organization_id}").status_code == 403

    client.cookies.set("session_token", session_for(owner_id))
    requested = client.delete(f"/organizations/{organization_id}")
    assert requested.status_code == 200
    assert requested.json()["deletion_requested_at"] is not None

    me = client.get("/auth/me").json()
    assert me["deletion_requested_at"] is not None

    cancelled = client.post(
        f"/organizations/{organization_id}/cancel-deletion"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["deletion_requested_at"] is None

    requested_again = client.delete(f"/organizations/{organization_id}")
    assert requested_again.status_code == 200
    assert requested_again.json()["deletion_requested_at"] is not None

    # A fresh request is inside the grace period and must survive the cleanup.
    purge_expired_organizations()
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT 1 FROM organizations WHERE id = :id"),
                {"id": organization_id},
            ).scalar_one_or_none()
            is not None
        )


def test_cleanup_purges_expired_workspace_and_preserves_accounts(client):
    organization_id = create_organization("Old Org")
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
    session_for(owner_id)
    session_for(employee_id)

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
                "VALUES (:company_id, 'Order', 'New', :employee_id) "
                "RETURNING id"
            ),
            {"company_id": company_id, "employee_id": employee_id},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO invitations "
                "(organization_id, email, role, token_hash, expires_at) "
                "VALUES (:organization_id, 'invite@example.com', 'Employee', "
                ":token_hash, NOW() + INTERVAL '1 day')"
            ),
            {
                "organization_id": organization_id,
                "token_hash": "a" * 64,
            },
        )
        connection.execute(
            text(
                "UPDATE organizations SET deletion_requested_at = "
                "NOW() - INTERVAL '31 days' WHERE id = :organization_id"
            ),
            {"organization_id": organization_id},
        )

    removed = purge_expired_organizations()
    assert removed == [
        {
            "id": organization_id,
            "name": "Old Org",
            "detached_users": 2,
        }
    ]

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM organizations")
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM orders WHERE id = :order_id"),
                {"order_id": order_id},
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM client_companies")
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM invitations")
            ).scalar_one()
            == 0
        )
        users = connection.execute(
            text(
                "SELECT id, organization_id, role FROM users "
                "WHERE id IN (:owner_id, :employee_id) ORDER BY id"
            ),
            {"owner_id": owner_id, "employee_id": employee_id},
        ).mappings().all()
        assert len(users) == 2
        for user in users:
            assert user["organization_id"] is None
            assert user["role"] is None
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM sessions")
            ).scalar_one()
            == 0
        )

    # The account survives and can sign in into onboarding.
    fresh = client.post(
        "/auth/login",
        json={"email": "employee@example.com", "password": "Password123!"},
    )
    assert fresh.status_code == 200
    me = client.get("/auth/me").json()
    assert me["organization_id"] is None
    assert me["role"] is None


def test_transfer_cannot_target_scheduled_deletion(client):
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
    client.cookies.set("session_token", session_for(owner_id))
    client.delete(f"/organizations/{organization_id}")

    response = client.post(
        f"/organizations/{organization_id}/transfer",
        json={"user_id": employee_id, "previous_owner_role": "Admin"},
    )
    assert response.status_code == 409
