"""Users endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from database import engine
from dependencies import require_admin, require_organization
from schemas.users import UserRoleUpdate

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("")
def get_users(user=Depends(require_organization)):
    with engine.connect() as connection:
        query = text(
            "SELECT id, name, email, role "
            "FROM users "
            "WHERE organization_id = :organization_id "
            "ORDER BY "
            "CASE role "
            "WHEN 'Owner' THEN 1 "
            "WHEN 'Admin' THEN 2 "
            "ELSE 3 "
            "END, "
            "name"
        )
        results = connection.execute(
            query,
            {"organization_id": user["organization_id"]},
        )
        users = results.mappings().all()

        return [dict(user) for user in users]


@router.patch("/{user_id}/role")
def update_user_role(
    user_id: int,
    update: UserRoleUpdate,
    user=Depends(require_admin),
):
    with engine.begin() as connection:
        target_query = text(
            "SELECT id, role "
            "FROM users "
            "WHERE id = :user_id "
            "AND organization_id = :organization_id "
            "FOR UPDATE"
        )
        result = connection.execute(
            target_query,
            {
                "user_id": user_id,
                "organization_id": user["organization_id"],
            },
        )
        target = result.mappings().one_or_none()

        if target is None:
            raise HTTPException(status_code=404, detail="User not found")

        if target["role"] == "Owner":
            raise HTTPException(
                status_code=403,
                detail="Owner role cannot be changed",
            )

        if user["role"] == "Admin":
            if target["role"] != "Employee":
                raise HTTPException(
                    status_code=403,
                    detail="Admins can only manage employees",
                )
            if update.role != "Employee":
                raise HTTPException(
                    status_code=403,
                    detail="Admins cannot assign administrators",
                )

        query = text(
            "UPDATE users "
            "SET role = :role "
            "WHERE id = :user_id "
            "AND organization_id = :organization_id "
            "RETURNING id, name, email, role"
        )
        result = connection.execute(
            query,
            {
                "role": update.role,
                "user_id": user_id,
                "organization_id": user["organization_id"],
            },
        )
        updated_user = result.mappings().one()

        return dict(updated_user)


@router.delete("/{user_id}")
def delete_user(user_id: int, user=Depends(require_admin)):
    if user_id == user["id"]:
        raise HTTPException(
            status_code=400,
            detail="You cannot delete yourself",
        )

    with engine.begin() as connection:
        target_query = text(
            "SELECT id, role "
            "FROM users "
            "WHERE id = :user_id "
            "AND organization_id = :organization_id "
            "FOR UPDATE"
        )
        result = connection.execute(
            target_query,
            {
                "user_id": user_id,
                "organization_id": user["organization_id"],
            },
        )
        target = result.mappings().one_or_none()

        if target is None:
            raise HTTPException(status_code=404, detail="User not found")

        if target["role"] == "Owner":
            raise HTTPException(
                status_code=403,
                detail="Owner cannot be deleted",
            )

        if user["role"] == "Admin" and target["role"] != "Employee":
            raise HTTPException(
                status_code=403,
                detail="Admins can only delete employees",
            )

        connection.execute(
            text(
                "UPDATE orders "
                "SET assignee_id = NULL "
                "WHERE assignee_id = :user_id"
            ),
            {"user_id": user_id},
        )
        connection.execute(
            text("DELETE FROM comments WHERE user_id = :user_id"),
            {"user_id": user_id},
        )
        connection.execute(
            text("DELETE FROM activities WHERE user_id = :user_id"),
            {"user_id": user_id},
        )
        connection.execute(
            text("DELETE FROM sessions WHERE user_id = :user_id"),
            {"user_id": user_id},
        )
        connection.execute(
            text(
                "DELETE FROM users "
                "WHERE id = :user_id "
                "AND organization_id = :organization_id"
            ),
            {
                "user_id": user_id,
                "organization_id": user["organization_id"],
            },
        )

        return {"id": user_id}
