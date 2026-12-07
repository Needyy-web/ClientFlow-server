"""Account and organization settings summary."""

from fastapi import APIRouter, Depends
from sqlalchemy import text

from database import engine
from dependencies import get_current_user

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get("")
def get_settings(user=Depends(get_current_user)):
    with engine.connect() as connection:
        profile = connection.execute(
            text(
                "SELECT users.id, users.name, users.email, users.role, "
                "users.organization_id, users.email_verified_at, users.created_at, "
                "users.organization_joined_at, users.avatar_updated_at, "
                "(users.avatar_data IS NOT NULL) AS has_avatar, "
                "organizations.name AS organization_name, "
                "organizations.created_at AS organization_created_at, "
                "organizations.deletion_requested_at, "
                "(SELECT new_email FROM user_tokens t WHERE t.user_id = users.id "
                " AND t.purpose = 'email_change' AND t.used_at IS NULL "
                " AND t.expires_at > NOW() ORDER BY t.id DESC LIMIT 1) AS pending_email "
                "FROM users "
                "LEFT JOIN organizations ON organizations.id = users.organization_id "
                "WHERE users.id = :user_id"
            ),
            {"user_id": user["id"]},
        ).mappings().one()

        organization = None
        counts = None
        if profile["organization_id"] is not None:
            owner = connection.execute(
                text(
                    "SELECT id, name FROM users "
                    "WHERE organization_id = :organization_id AND role = 'Owner' "
                    "ORDER BY id LIMIT 1"
                ),
                {"organization_id": profile["organization_id"]},
            ).mappings().one_or_none()
            organization = {
                "id": profile["organization_id"],
                "name": profile["organization_name"],
                "created_at": profile["organization_created_at"],
                "deletion_requested_at": profile["deletion_requested_at"],
                "owner": dict(owner) if owner is not None else None,
            }
            counts = dict(
                connection.execute(
                    text(
                        "SELECT "
                        "(SELECT COUNT(*) FROM client_companies "
                        " WHERE organization_id = :organization_id) AS clients, "
                        "(SELECT COUNT(*) FROM orders o "
                        " JOIN client_companies c ON c.id = o.client_company_id "
                        " WHERE c.organization_id = :organization_id) AS orders, "
                        "(SELECT COUNT(*) FROM users "
                        " WHERE organization_id = :organization_id) AS employees"
                    ),
                    {"organization_id": profile["organization_id"]},
                ).mappings().one()
            )

    return {
        "user": {
            "id": profile["id"],
            "name": profile["name"],
            "email": profile["email"],
            "pending_email": profile["pending_email"],
            "role": profile["role"],
            "organization_id": profile["organization_id"],
            "email_verified_at": profile["email_verified_at"],
            "created_at": profile["created_at"],
            "organization_joined_at": profile["organization_joined_at"],
            "has_avatar": profile["has_avatar"],
            "avatar_updated_at": profile["avatar_updated_at"],
        },
        "organization": organization,
        "counts": counts,
    }
