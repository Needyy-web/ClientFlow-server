"""Authentication endpoints."""

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import text

from database import engine
from dependencies import get_current_user
from rate_limit import client_ip, enforce, limiter
from schemas.auth import LoginRequest
from security import (
    DUMMY_PASSWORD_HASH,
    SESSION_COOKIE_NAME,
    create_session,
    hash_token,
    session_cookie_secure,
    set_session_cookie,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

LOGIN_IP_LIMIT = 300
LOGIN_IP_WINDOW = 300
LOGIN_EMAIL_LIMIT = 10
LOGIN_EMAIL_WINDOW = 300


def login_attempt_key(email: str) -> str:
    return f"login:email:{email}"


@router.post("/login")
def login(
    request: LoginRequest,
    response: Response,
    http_request: Request,
):
    email = str(request.email).strip().lower()
    enforce(
        f"login:ip:{client_ip(http_request)}",
        limit=LOGIN_IP_LIMIT,
        window_seconds=LOGIN_IP_WINDOW,
    )

    with engine.begin() as connection:
        select_query = text(
            "SELECT id, organization_id, password_hash, email "
            "FROM users "
            "WHERE LOWER(email) = LOWER(:email) "
        )
        result = connection.execute(select_query, {"email": email})
        user = result.mappings().one_or_none()

        if user is None:
            # Keep the unknown-email path as expensive as a real bcrypt check.
            verify_password(request.password, DUMMY_PASSWORD_HASH)
            enforce(
                login_attempt_key(email),
                limit=LOGIN_EMAIL_LIMIT,
                window_seconds=LOGIN_EMAIL_WINDOW,
            )
            raise HTTPException(
                status_code=401,
                detail="Incorrect email or password",
            )

        if not verify_password(request.password, user["password_hash"]):
            enforce(
                login_attempt_key(email),
                limit=LOGIN_EMAIL_LIMIT,
                window_seconds=LOGIN_EMAIL_WINDOW,
            )
            raise HTTPException(
                status_code=401,
                detail="Incorrect email or password",
            )

        limiter.reset(login_attempt_key(email))
        token = create_session(connection, user["id"])
        user_id = user["id"]

    set_session_cookie(
        response,
        token,
        secure=session_cookie_secure(http_request),
    )
    return {
        "message": "Logged in successfully",
        "user_id": user_id,
    }


@router.get("/me")
def me(user=Depends(get_current_user)):
    return user


@router.post("/logout")
def logout(response: Response, session_token: str | None = Cookie(default=None)):
    with engine.begin() as connection:
        if session_token:
            token_hash = hash_token(session_token)
            query = text(
                "DELETE FROM sessions "
                "WHERE token_hash = :token_hash "
            )
            connection.execute(query, {"token_hash": token_hash})

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")

    return {"message": "Logged out successfully"}
