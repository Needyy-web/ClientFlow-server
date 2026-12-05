"""Organizations endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import engine
from dependencies import get_current_user, require_organization, require_owner
from schemas.organizations import OrganizationCreate, OrganizationUpdate

router = APIRouter(prefix="/organizations", tags=["Organizations"])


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
                "UPDATE users SET organization_id = :organization_id, role = 'Owner' "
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


@router.delete("/{organization_id}")
def delete_organization(organization_id: int, user=Depends(require_owner)):
    if organization_id != user["organization_id"]:
        raise HTTPException(status_code=404, detail="Organization not deleted.")

    with engine.begin() as connection:
        has_users = connection.execute(
            text(
                "SELECT EXISTS ("
                "SELECT 1 FROM users "
                "WHERE organization_id = :organization_id"
                ")"
            ),
            {"organization_id": user["organization_id"]},
        ).scalar_one()

        if has_users:
            raise HTTPException(
                status_code=409,
                detail="Organization still has users.",
            )

        query = text(
            "DELETE FROM organizations "
            "WHERE organizations.id = :id "
            "AND organizations.id = :organization_id "
            "RETURNING name, id, created_at"
        )
        try:
            result = connection.execute(
                query,
                {"id": organization_id, "organization_id": user["organization_id"]},
            )
        except IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Organization still has related records.",
            )

        deleted_organization = result.mappings().one_or_none()
        if deleted_organization is None:
            raise HTTPException(
                status_code=404,
                detail="Organization not deleted.",
            )
        return dict(deleted_organization)
