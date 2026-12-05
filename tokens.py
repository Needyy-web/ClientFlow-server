"""One-time account tokens shared by verification and recovery flows."""

from __future__ import annotations

import os
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import text

from security import generate_token, hash_token

TOKEN_PURPOSES = {"email_verify", "password_reset", "email_change"}

EMAIL_VERIFY_TTL = timedelta(hours=24)
PASSWORD_RESET_TTL = timedelta(hours=1)
EMAIL_CHANGE_TTL = timedelta(hours=24)

TTL_BY_PURPOSE = {
    "email_verify": EMAIL_VERIFY_TTL,
    "password_reset": PASSWORD_RESET_TTL,
    "email_change": EMAIL_CHANGE_TTL,
}


def frontend_url(path: str) -> str:
    base = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")
    if not path.startswith("/"):
        path = f"/{path}"
    return f"{base}{path}"


def issue_token(
    connection,
    *,
    user_id: int,
    purpose: str,
    new_email: str | None = None,
) -> str:
    """Create a token, invalidating the previous active token for the purpose."""

    if purpose not in TOKEN_PURPOSES:
        raise ValueError("Unknown token purpose")

    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"user-token:{user_id}:{purpose}"},
    )
    connection.execute(
        text(
            "UPDATE user_tokens SET used_at = NOW() "
            "WHERE user_id = :user_id AND purpose = :purpose AND used_at IS NULL"
        ),
        {"user_id": user_id, "purpose": purpose},
    )

    token = generate_token()
    connection.execute(
        text(
            "INSERT INTO user_tokens "
            "(user_id, purpose, token_hash, new_email, expires_at) "
            "VALUES (:user_id, :purpose, :token_hash, :new_email, :expires_at)"
        ),
        {
            "user_id": user_id,
            "purpose": purpose,
            "token_hash": hash_token(token),
            "new_email": new_email,
            "expires_at": datetime.now() + TTL_BY_PURPOSE[purpose],
        },
    )
    return token


def consume_token(connection, *, token: str, purpose: str):
    """Atomically mark a token as used and return its row.

    The caller must perform the business action in the same transaction: if it
    fails, the token consumption is rolled back as well.
    """

    if purpose not in TOKEN_PURPOSES:
        raise ValueError("Unknown token purpose")

    result = connection.execute(
        text(
            "UPDATE user_tokens SET used_at = NOW() "
            "WHERE token_hash = :token_hash "
            "AND purpose = :purpose "
            "AND used_at IS NULL "
            "AND expires_at > NOW() "
            "RETURNING id, user_id, new_email"
        ),
        {"token_hash": hash_token(token), "purpose": purpose},
    )
    record = result.mappings().one_or_none()
    if record is None:
        raise HTTPException(
            status_code=400,
            detail="Token is invalid or expired",
        )
    return record
