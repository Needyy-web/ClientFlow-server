"""Current-user profile and avatar endpoints."""

from __future__ import annotations

from io import BytesIO

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import text

from database import engine
from dependencies import get_current_user
from organization_cleanup import purge_organization
from rate_limit import client_ip, enforce
from schemas.profile import AccountDelete, ProfileUpdate
from security import SESSION_COOKIE_NAME, verify_password

router = APIRouter(prefix="/users/me", tags=["Profile"])

MAX_AVATAR_BYTES = 2 * 1024 * 1024
AVATAR_SIZE = 512
ALLOWED_AVATAR_TYPES = {"image/jpeg", "image/png", "image/webp"}

PROFILE_QUERY = (
    "SELECT users.id, users.name, users.email, users.role, "
    "users.organization_id, users.email_verified_at, users.created_at, "
    "users.avatar_updated_at, "
    "(users.avatar_data IS NOT NULL) AS has_avatar, "
    "organizations.name AS organization_name "
    "FROM users "
    "LEFT JOIN organizations ON organizations.id = users.organization_id "
    "WHERE users.id = :user_id"
)


def _load_profile(user_id: int) -> dict:
    with engine.connect() as connection:
        row = connection.execute(
            text(PROFILE_QUERY),
            {"user_id": user_id},
        ).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    return dict(row)


@router.get("")
def get_profile(user=Depends(get_current_user)):
    return _load_profile(user["id"])


@router.patch("")
def update_profile(
    payload: ProfileUpdate,
    user=Depends(get_current_user),
):
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET name = :name WHERE id = :user_id"),
            {"name": payload.name.strip(), "user_id": user["id"]},
        )
    return _load_profile(user["id"])


@router.delete("")
def delete_account(
    payload: AccountDelete,
    response: Response,
    http_request: Request,
    user=Depends(get_current_user),
):
    """Delete the current account after re-checking its password.

    An owner may only leave an empty organization; otherwise ownership must be
    transferred or the whole organization deleted first. When the owner is the
    last member, the workspace is removed together with the account.
    """

    enforce(
        f"account-delete:ip:{client_ip(http_request)}",
        limit=5,
        window_seconds=900,
    )

    with engine.begin() as connection:
        # Match ownership transfer and cleanup lock order.
        if user["organization_id"] is not None:
            connection.execute(
                text("SELECT id FROM organizations WHERE id = :id FOR UPDATE"),
                {"id": user["organization_id"]},
            )
        account = connection.execute(
            text(
                "SELECT id, password_hash, organization_id, role "
                "FROM users WHERE id = :user_id FOR UPDATE"
            ),
            {"user_id": user["id"]},
        ).mappings().one_or_none()

        if account is None:
            raise HTTPException(status_code=404, detail="User not found")

        if not verify_password(payload.password, account["password_hash"]):
            raise HTTPException(
                status_code=400,
                detail="Password is incorrect",
            )

        organization_id = account["organization_id"]

        if organization_id is not None and organization_id != user["organization_id"]:
            raise HTTPException(status_code=409, detail="Organization membership changed")
        if organization_id is not None and account["role"] == "Owner":
            other_members = connection.execute(
                text(
                    "SELECT COUNT(*) FROM users "
                    "WHERE organization_id = :organization_id "
                    "AND id <> :user_id"
                ),
                {
                    "organization_id": organization_id,
                    "user_id": user["id"],
                },
            ).scalar_one()

            if other_members > 0:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Transfer ownership or delete the organization "
                        "before deleting the owner account"
                    ),
                )

            purge_organization(connection, organization_id)
        else:
            connection.execute(
                text(
                    "UPDATE orders SET assignee_id = NULL "
                    "WHERE assignee_id = :user_id"
                ),
                {"user_id": user["id"]},
            )

        connection.execute(
            text("DELETE FROM sessions WHERE user_id = :user_id"),
            {"user_id": user["id"]},
        )
        connection.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user["id"]},
        )

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"message": "Account deleted"}


def _normalize_avatar(content: bytes) -> bytes:
    try:
        with Image.open(BytesIO(content)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"} or source.width * source.height > 20_000_000:
                raise ValueError("Image format or dimensions not supported")
            source.verify()
        with Image.open(BytesIO(content)) as source:
            source.seek(0)
            image = ImageOps.exif_transpose(source)
            image = image.convert("RGB")
            width, height = image.size
            side = min(width, height)
            left = (width - side) // 2
            top = (height - side) // 2
            image = image.crop((left, top, left + side, top + side))
            image = image.resize(
                (AVATAR_SIZE, AVATAR_SIZE),
                Image.Resampling.LANCZOS,
            )
            output = BytesIO()
            image.save(output, format="JPEG", quality=88, optimize=True)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(status_code=400, detail="Invalid image")


@router.put("/avatar")
async def upload_avatar(
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    if file.content_type not in ALLOWED_AVATAR_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Only JPEG, PNG and WebP images are supported",
        )

    content = await file.read(MAX_AVATAR_BYTES + 1)
    if len(content) > MAX_AVATAR_BYTES:
        raise HTTPException(status_code=400, detail="Image is larger than 2 MB")
    if not content:
        raise HTTPException(status_code=400, detail="Empty image")

    normalized = _normalize_avatar(content)

    with engine.begin() as connection:
        row = connection.execute(
            text(
                "UPDATE users "
                "SET avatar_data = :data, "
                "avatar_content_type = 'image/jpeg', "
                "avatar_updated_at = NOW() "
                "WHERE id = :user_id "
                "RETURNING avatar_updated_at"
            ),
            {"data": normalized, "user_id": user["id"]},
        ).mappings().one_or_none()

    if row is None:
        raise HTTPException(status_code=404, detail="User not found")

    return {
        "has_avatar": True,
        "avatar_updated_at": row["avatar_updated_at"],
    }


@router.delete("/avatar")
def delete_avatar(user=Depends(get_current_user)):
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE users SET avatar_data = NULL, "
                "avatar_content_type = NULL, avatar_updated_at = NULL "
                "WHERE id = :user_id"
            ),
            {"user_id": user["id"]},
        )
    return {"has_avatar": False}


@router.get("/avatar")
def get_avatar(user=Depends(get_current_user)):
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT avatar_data, avatar_content_type, avatar_updated_at "
                "FROM users WHERE id = :user_id"
            ),
            {"user_id": user["id"]},
        ).mappings().one_or_none()

    if row is None or row["avatar_data"] is None:
        raise HTTPException(status_code=404, detail="Avatar not found")

    return Response(
        content=bytes(row["avatar_data"]),
        media_type=row["avatar_content_type"],
        headers={"Cache-Control": "private, max-age=300"},
    )
