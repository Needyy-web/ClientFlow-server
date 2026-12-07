"""Session token and role dependencies."""

from fastapi import Cookie, Depends, HTTPException
from sqlalchemy import text

from database import engine
from demo_mode import is_demo_account, is_demo_mode
from security import hash_token


def get_current_user(session_token: str | None = Cookie(default=None)):
    if not session_token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    token_hash = hash_token(session_token)

    with engine.begin() as connection:
        query = text(
            "SELECT users.id, users.name, users.organization_id, users.role, "
            "users.email, users.email_verified_at, users.created_at, "
            "users.avatar_updated_at, users.theme, users.language, "
            "users.date_format, users.notify_email, users.notify_in_app, "
            "(users.avatar_data IS NOT NULL) AS has_avatar, "
            "organizations.name AS organization_name, "
            "organizations.deletion_requested_at "
            "FROM sessions "
            "JOIN users ON users.id = sessions.user_id "
            "LEFT JOIN organizations ON organizations.id = users.organization_id "
            "WHERE sessions.token_hash = :token_hash "
            "AND sessions.expires_at > NOW()"
        )
        result = connection.execute(query, {"token_hash": token_hash})
        token_user = result.mappings().one_or_none()

        if not token_user or (is_demo_mode() and not is_demo_account(token_user)):
            raise HTTPException(status_code=401, detail="Invalid token")
        return dict(token_user)


def require_organization(user=Depends(get_current_user)):
    if user["organization_id"] is None:
        raise HTTPException(
            status_code=403,
            detail="Organization is required",
        )
    return user


def require_admin(user=Depends(require_organization)):
    if user["role"] not in ("Owner", "Admin"):
        raise HTTPException(status_code=403, detail="Not allowed")
    return user


def require_owner(user=Depends(require_organization)):
    if user["role"] != "Owner":
        raise HTTPException(status_code=403, detail="Not allowed")
    return user
