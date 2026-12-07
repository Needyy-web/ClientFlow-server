"""Password, token and session helpers shared by authentication flows."""

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Request, Response
from sqlalchemy import text

SESSION_COOKIE_NAME = "session_token"


def _session_ttl() -> timedelta:
    raw = os.getenv("SESSION_TTL_DAYS", "7").strip()
    try:
        days = int(raw)
    except ValueError:
        days = 7
    return timedelta(days=max(1, min(days, 30)))


SESSION_TTL = _session_ttl()

# A real bcrypt hash is checked even for unknown emails so response timing does
# not reveal whether an account exists.
DUMMY_PASSWORD_HASH = bcrypt.hashpw(
    b"clientflow-dummy-password",
    bcrypt.gensalt(),
).decode("utf-8")


def hash_password(password: str) -> str:
    password_bytes = password.encode("utf-8")
    return bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except ValueError:
        # bcrypt 5 raises for passwords longer than 72 bytes.
        return False


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(connection, user_id: int) -> str:
    token = generate_token()
    connection.execute(
        text(
            "INSERT INTO sessions (user_id, token_hash, expires_at) "
            "VALUES (:user_id, :token_hash, :expires_at)"
        ),
        {
            "user_id": user_id,
            "token_hash": hash_token(token),
            "expires_at": datetime.now(timezone.utc) + SESSION_TTL,
        },
    )
    return token


def session_cookie_secure(request: Request) -> bool:
    """Use HTTPS in production, with an explicit deployment override."""

    if os.getenv("ENVIRONMENT", "development").strip().lower() in {"production", "prod"}:
        return True
    override = os.getenv("SESSION_COOKIE_SECURE")
    if override is not None and override.strip():
        return override.strip().lower() in {"1", "true", "yes", "on"}
    return request.url.scheme == "https"


def set_session_cookie(response: Response, token: str, *, secure: bool) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=int(SESSION_TTL.total_seconds()),
        path="/",
    )
