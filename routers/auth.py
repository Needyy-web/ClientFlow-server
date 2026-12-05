"""Authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import engine
from dependencies import get_current_user
from mailer import MailDeliveryError, send_email
from rate_limit import client_ip, enforce, limiter
from schemas.auth import (
    LoginRequest,
    RegisterConfirm,
    RegisterRequest,
    RegisterResend,
)
from security import (
    DUMMY_PASSWORD_HASH,
    SESSION_COOKIE_NAME,
    create_session,
    hash_password,
    hash_token,
    session_cookie_secure,
    set_session_cookie,
    verify_password,
)
from tokens import consume_token, frontend_url, issue_token

router = APIRouter(prefix="/auth", tags=["auth"])

LOGIN_IP_LIMIT = 300
LOGIN_IP_WINDOW = 300
LOGIN_EMAIL_LIMIT = 10
LOGIN_EMAIL_WINDOW = 300
REGISTER_IP_LIMIT = 20
REGISTER_IP_WINDOW = 3600


def login_attempt_key(email: str) -> str:
    return f"login:email:{email}"


def _send_verification_email(email: str, token: str) -> None:
    link = frontend_url(f"/verify-email/{token}")
    send_email(
        to=email,
        subject="Подтверждение почты в ClientFlow",
        text=(
            "Здравствуйте!\n\n"
            "Подтвердите адрес почты, чтобы завершить регистрацию в ClientFlow:\n"
            f"{link}\n\n"
            "Ссылка действует 24 часа. Если вы не регистрировались, проигнорируйте письмо."
        ),
    )


@router.post("/register", status_code=202)
def register(
    request: RegisterRequest,
    http_request: Request,
):
    enforce(
        f"register:ip:{client_ip(http_request)}",
        limit=REGISTER_IP_LIMIT,
        window_seconds=REGISTER_IP_WINDOW,
    )
    email = str(request.email).strip().lower()
    token: str | None = None

    try:
        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"register:{email}"},
            )
            existing = connection.execute(
                text(
                    "SELECT id, email_verified_at FROM users "
                    "WHERE LOWER(email) = LOWER(:email)"
                ),
                {"email": email},
            ).mappings().one_or_none()

            if existing is None:
                result = connection.execute(
                    text(
                        "INSERT INTO users (name, email, password_hash) "
                        "VALUES (:name, :email, :password_hash) "
                        "RETURNING id"
                    ),
                    {
                        "name": request.name.strip(),
                        "email": email,
                        "password_hash": hash_password(request.password),
                    },
                )
                user_id = result.scalar_one()
                token = issue_token(
                    connection,
                    user_id=user_id,
                    purpose="email_verify",
                )
            elif existing["email_verified_at"] is None:
                token = issue_token(
                    connection,
                    user_id=existing["id"],
                    purpose="email_verify",
                )
    except IntegrityError:
        # A concurrent request created the account. Treat it exactly like an
        # already registered address to avoid account enumeration.
        token = None

    if token is not None:
        try:
            _send_verification_email(email, token)
        except MailDeliveryError:
            raise HTTPException(
                status_code=503,
                detail="Email delivery is not configured",
            )

    return {
        "message": "If the address is new, a verification email has been sent"
    }


@router.post("/register/resend", status_code=202)
def resend_verification(
    request: RegisterResend,
    http_request: Request,
):
    enforce(
        f"register:resend:{client_ip(http_request)}",
        limit=REGISTER_IP_LIMIT,
        window_seconds=REGISTER_IP_WINDOW,
    )
    email = str(request.email).strip().lower()
    token: str | None = None

    with engine.begin() as connection:
        existing = connection.execute(
            text(
                "SELECT id FROM users "
                "WHERE LOWER(email) = LOWER(:email) "
                "AND email_verified_at IS NULL"
            ),
            {"email": email},
        ).mappings().one_or_none()
        if existing is not None:
            token = issue_token(
                connection,
                user_id=existing["id"],
                purpose="email_verify",
            )

    if token is not None:
        try:
            _send_verification_email(email, token)
        except MailDeliveryError:
            raise HTTPException(
                status_code=503,
                detail="Email delivery is not configured",
            )

    return {
        "message": "If the address needs verification, an email has been sent"
    }


@router.post("/register/confirm")
def confirm_registration(
    request: RegisterConfirm,
    http_request: Request,
    response: Response,
):
    with engine.begin() as connection:
        token_row = consume_token(
            connection,
            token=request.token,
            purpose="email_verify",
        )
        user = connection.execute(
            text(
                "UPDATE users "
                "SET email_verified_at = COALESCE(email_verified_at, NOW()) "
                "WHERE id = :user_id "
                "RETURNING id, name, email, role, organization_id"
            ),
            {"user_id": token_row["user_id"]},
        ).mappings().one_or_none()

        if user is None:
            raise HTTPException(status_code=400, detail="User not found")

        session_token = create_session(connection, user["id"])

    set_session_cookie(
        response,
        session_token,
        secure=session_cookie_secure(http_request),
    )
    return {
        "message": "Email confirmed",
        "user_id": user["id"],
    }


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
            "SELECT id, organization_id, password_hash, email, email_verified_at "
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

        if user["email_verified_at"] is None:
            raise HTTPException(
                status_code=403,
                detail="Email is not verified",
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
