"""Organizations endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from database import engine
from dependencies import get_current_user, require_organization, require_owner
from schemas.organizations import (
    OrganizationCreate,
    OrganizationTransfer,
    OrganizationUpdate,
)

router = APIRouter(prefix="/organizations", tags=["Organizations"])


def _lock_owned_organization(connection, organization_id, user):
    if organization_id != user["organization_id"]:
        raise HTTPException(status_code=404, detail="Organization not found")
    organization = connection.execute(
        text(
            "SELECT id, deletion_requested_at FROM organizations "
            "WHERE id = :id FOR UPDATE"
        ),
        {"id": organization_id},
    ).mappings().one_or_none()
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    owner_id = connection.execute(
        text("SELECT id FROM users WHERE organization_id = :id AND role = 'Owner'"),
        {"id": organization_id},
    ).scalar_one_or_none()
    if owner_id != user["id"]:
        raise HTTPException(status_code=403, detail="Not allowed")
    return organization



@router.post("", status_code=201)
def create_organization(
    organization: OrganizationCreate,
    user=Depends(get_current_user),
):
    if user["email_verified_at"] is None:
        raise HTTPException(status_code=403, detail="Email is not verified")

    with engine.begin() as connection:
        locked = connection.execute(
            text(
                "SELECT id, organization_id FROM users "
                "WHERE id = :user_id FOR UPDATE"
            ),
            {"user_id": user["id"]},
        ).mappings().one_or_none()

        if locked is None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        if locked["organization_id"] is not None:
            raise HTTPException(
                status_code=409,
                detail="User already belongs to an organization",
            )

        result = connection.execute(
            text(
                "INSERT INTO organizations (name) "
                "VALUES (:name) RETURNING id, name, created_at"
            ),
            {"name": organization.name.strip()},
        )
        created = result.mappings().one()

        connection.execute(
            text(
                "UPDATE users SET organization_id = :organization_id, "
                "role = 'Owner', organization_joined_at = NOW() "
                "WHERE id = :user_id AND organization_id IS NULL"
            ),
            {
                "organization_id": created["id"],
                "user_id": locked["id"],
            },
        )

    return dict(created)


@router.get("")
def get_organizations(user=Depends(require_organization)):
    with engine.connect() as connection:
        query = text(
            "SELECT organizations.id, organizations.name, organizations.created_at, "
            "organizations.deletion_requested_at FROM organizations "
            "WHERE id = :organization_id "
        )
        result = connection.execute(
            query,
            {"organization_id": user["organization_id"]},
        )
        organization = result.mappings().one_or_none()

        if organization is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        return dict(organization)


@router.patch("/{organization_id}")
def patched_organization(
    organization_id: int,
    organization: OrganizationUpdate,
    user=Depends(require_owner),
):
    with engine.begin() as connection:
        _lock_owned_organization(connection, organization_id, user)
        query = text(
            "UPDATE organizations "
            "SET name = :name "
            "WHERE organizations.id = :id "
            "AND id = :organization_id "
            "RETURNING name, id, created_at"
        )
        result = connection.execute(
            query,
            {
                "name": organization.name.strip(),
                "id": organization_id,
                "organization_id": user["organization_id"],
            },
        )
        patched_organization = result.mappings().one_or_none()
        if patched_organization is None:
            raise HTTPException(
                status_code=404,
                detail="Organization not patched.",
            )
        return dict(patched_organization)


@router.post("/{organization_id}/transfer")
def transfer_ownership(
    organization_id: int,
    payload: OrganizationTransfer,
    user=Depends(require_owner),
):
    """Hand the organization to an existing member.

    Roles are swapped in one transaction under row locks, so exactly one owner
    remains even if two transfers are submitted concurrently.
    """

    with engine.begin() as connection:
        organization = _lock_owned_organization(connection, organization_id, user)

        if organization["deletion_requested_at"] is not None:
            raise HTTPException(
                status_code=409,
                detail="Organization is scheduled for deletion",
            )

        members = connection.execute(
            text(
                "SELECT id, role FROM users "
                "WHERE organization_id = :organization_id "
                "ORDER BY id FOR UPDATE"
            ),
            {"organization_id": organization_id},
        ).mappings().all()

        owners = [member for member in members if member["role"] == "Owner"]

        if len(owners) != 1 or owners[0]["id"] != user["id"]:
            raise HTTPException(
                status_code=409,
                detail="Ownership state changed, reload the page",
            )

        target = next(
            (member for member in members if member["id"] == payload.user_id),
            None,
        )

        if target is None:
            raise HTTPException(status_code=404, detail="Employee not found")

        if target["id"] == user["id"]:
            raise HTTPException(
                status_code=400,
                detail="Ownership cannot be transferred to yourself",
            )

        connection.execute(
            text(
                "UPDATE users SET role = :role "
                "WHERE id = :user_id AND organization_id = :organization_id"
            ),
            {
                "role": payload.previous_owner_role,
                "user_id": user["id"],
                "organization_id": organization_id,
            },
        )
        connection.execute(
            text(
                "UPDATE users SET role = 'Owner' "
                "WHERE id = :user_id AND organization_id = :organization_id"
            ),
            {
                "user_id": target["id"],
                "organization_id": organization_id,
            },
        )

    return {
        "message": "Ownership transferred",
        "organization_id": organization_id,
        "new_owner_id": target["id"],
    }


@router.delete("/{organization_id}")
def request_organization_deletion(
    organization_id: int,
    user=Depends(require_owner),
):
    """Schedule organization deletion after a 30-day grace period."""

    with engine.begin() as connection:
        _lock_owned_organization(connection, organization_id, user)
        row = connection.execute(
            text(
                "UPDATE organizations "
                "SET deletion_requested_at = COALESCE(deletion_requested_at, NOW()) "
                "WHERE id = :organization_id "
                "RETURNING id, name, created_at, deletion_requested_at"
            ),
            {"organization_id": organization_id},
        ).mappings().one_or_none()

        if row is None:
            raise HTTPException(status_code=404, detail="Organization not found")

    return dict(row)


@router.post("/{organization_id}/cancel-deletion")
def cancel_organization_deletion(
    organization_id: int,
    user=Depends(require_owner),
):
    with engine.begin() as connection:
        _lock_owned_organization(connection, organization_id, user)
        row = connection.execute(
            text(
                "UPDATE organizations "
                "SET deletion_requested_at = NULL "
                "WHERE id = :organization_id "
                "RETURNING id, name, created_at, deletion_requested_at"
            ),
            {"organization_id": organization_id},
        ).mappings().one_or_none()

        if row is None:
            raise HTTPException(status_code=404, detail="Organization not found")

    return dict(row)
