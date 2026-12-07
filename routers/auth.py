"""Authentication endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import engine
from demo_mode import DEMO_EMAIL, demo_password, is_demo_account, is_demo_mode, require_regular_mode
from dependencies import get_current_user
from emails import (
    email_change_email,
    password_reset_email,
    verification_email,
)
from mailer import MailDeliveryError, send_email
from rate_limit import client_ip, enforce, limiter
from schemas.auth import (
    EmailChangeConfirm,
    EmailChangeRequest,
    LoginRequest,
    PasswordChange,
    PasswordResetConfirm,
    PasswordResetRequest,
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
from tokens import consume_token, issue_token

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

LOGIN_IP_LIMIT = 300
LOGIN_IP_WINDOW = 300
LOGIN_EMAIL_LIMIT = 10
LOGIN_EMAIL_WINDOW = 300
REGISTER_IP_LIMIT = 20
REGISTER_IP_WINDOW = 3600
RESET_IP_LIMIT = 20
RESET_IP_WINDOW = 3600
RESET_EMAIL_LIMIT = 5
RESET_EMAIL_WINDOW = 900
SENSITIVE_ACCOUNT_LIMIT = 10
SENSITIVE_ACCOUNT_WINDOW = 900


def login_attempt_key(email: str) -> str:
    return f"login:email:{email}"


def _send_verification_email(
    email: str,
    token: str,
    language: str = "ru",
) -> None:
    content = verification_email(token, language)
    send_email(
        to=email,
        subject=content.subject,
        text=content.text,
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
    language = request.language

    try:
        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"register:{email}"},
            )
            existing = connection.execute(
                text(
                    "SELECT id, email_verified_at, language FROM users "
                    "WHERE LOWER(email) = LOWER(:email)"
                ),
                {"email": email},
            ).mappings().one_or_none()

            if existing is None:
                result = connection.execute(
                    text(
                        "INSERT INTO users (name, email, password_hash, language) "
                        "VALUES (:name, :email, :password_hash, :language) "
                        "RETURNING id"
                    ),
                    {
                        "name": request.name.strip(),
                        "email": email,
                        "password_hash": hash_password(request.password),
                        "language": language,
                    },
                )
                user_id = result.scalar_one()
                token = issue_token(
                    connection,
                    user_id=user_id,
                    purpose="email_verify",
                )
            elif existing["email_verified_at"] is None:
                # Supersede abandoned signups. Verification also requires the
                # password from the same signup, so a link alone cannot activate it.
                updated_id = connection.execute(
                    text(
                        "UPDATE users SET name = :name, language = :language, "
                        "password_hash = :password_hash WHERE id = :id "
                        "AND email_verified_at IS NULL RETURNING id"
                    ),
                    {
                        "name": request.name, "language": language,
                        "password_hash": hash_password(request.password), "id": existing["id"],
                    },
                ).scalar_one_or_none()
                if updated_id is not None:
                    token = issue_token(connection, user_id=updated_id, purpose="email_verify")
    except IntegrityError:
        # A concurrent request created the account. Treat it exactly like an
        # already registered address to avoid account enumeration.
        token = None

    if token is not None:
        try:
            _send_verification_email(email, token, language)
        except MailDeliveryError:
            logger.error("Could not deliver public account email")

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

    language = "ru"
    with engine.begin() as connection:
        existing = connection.execute(
            text(
                "SELECT id, language FROM users "
                "WHERE LOWER(email) = LOWER(:email) "
                "AND email_verified_at IS NULL"
            ),
            {"email": email},
        ).mappings().one_or_none()
        if existing is not None:
            language = existing["language"]
            token = issue_token(
                connection,
                user_id=existing["id"],
                purpose="email_verify",
            )

    if token is not None:
        try:
            _send_verification_email(email, token, language)
        except MailDeliveryError:
            logger.error("Could not deliver public account email")

    return {
        "message": "If the address needs verification, an email has been sent"
    }


@router.post("/register/confirm")
def confirm_registration(
    request: RegisterConfirm,
    http_request: Request,
    response: Response,
):
    enforce(f"register:confirm:ip:{client_ip(http_request)}", limit=60, window_seconds=300)
    enforce(f"register:confirm:token:{hash_token(request.token)}", limit=8, window_seconds=300)
    with engine.begin() as connection:
        account = connection.execute(
            text(
                "SELECT u.id, u.password_hash FROM users u "
                "JOIN user_tokens t ON t.user_id = u.id "
                "WHERE t.token_hash = :token_hash AND t.purpose = 'email_verify' "
                "AND t.used_at IS NULL AND t.expires_at > NOW() "
                "AND u.email_verified_at IS NULL FOR NO KEY UPDATE OF u"
            ),
            {"token_hash": hash_token(request.token)},
        ).mappings().one_or_none()
        if account is None or not verify_password(request.password, account["password_hash"]):
            raise HTTPException(status_code=400, detail="Verification link or password is invalid")

        consume_token(connection, token=request.token, purpose="email_verify")
        connection.execute(
            text("UPDATE users SET email_verified_at = NOW() WHERE id = :id"),
            {"id": account["id"]},
        )
        session_token = create_session(connection, account["id"])

    set_session_cookie(response, session_token, secure=session_cookie_secure(http_request))
    return {"message": "Email confirmed", "user_id": account["id"]}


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
            "SELECT u.id, u.organization_id, u.password_hash, u.email, "
            "u.email_verified_at, u.role, o.name AS organization_name "
            "FROM users u LEFT JOIN organizations o ON o.id = u.organization_id "
            "WHERE LOWER(u.email) = LOWER(:email) "
        )
        result = connection.execute(select_query, {"email": email})
        user = result.mappings().one_or_none()

        if user is None or (is_demo_mode() and not is_demo_account(user)):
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


@router.post("/demo-login")
def login_to_demo(response: Response, http_request: Request):
    if not is_demo_mode():
        raise HTTPException(status_code=404, detail="Not found")
    return login(LoginRequest(email=DEMO_EMAIL, password=demo_password()), response, http_request)


@router.get("/me")
def me(user=Depends(get_current_user)):
    return user


@router.post("/password-reset/request", status_code=202)
def request_password_reset(
    request: PasswordResetRequest,
    http_request: Request,
):
    email = str(request.email).strip().lower()
    enforce(
        f"password-reset:ip:{client_ip(http_request)}",
        limit=RESET_IP_LIMIT,
        window_seconds=RESET_IP_WINDOW,
    )
    enforce(
        f"password-reset:email:{email}",
        limit=RESET_EMAIL_LIMIT,
        window_seconds=RESET_EMAIL_WINDOW,
    )

    token: str | None = None
    language = "ru"

    with engine.begin() as connection:
        user = connection.execute(
            text(
                "SELECT id, language FROM users "
                "WHERE LOWER(email) = LOWER(:email) "
                "AND email_verified_at IS NOT NULL"
            ),
            {"email": email},
        ).mappings().one_or_none()

        if user is not None:
            language = user["language"]
            token = issue_token(
                connection,
                user_id=user["id"],
                purpose="password_reset",
            )

    if token is not None:
        content = password_reset_email(token, language)
        try:
            send_email(
                to=email,
                subject=content.subject,
                text=content.text,
            )
        except MailDeliveryError:
            logger.error("Could not deliver public account email")

    # Always the same response so the endpoint cannot be used to enumerate
    # registered addresses.
    return {"message": "If the account exists, a reset email has been sent"}


@router.post("/password-reset/confirm")
def confirm_password_reset(
    request: PasswordResetConfirm,
    response: Response,
    http_request: Request,
):
    enforce(
        f"password-reset-confirm:ip:{client_ip(http_request)}",
        limit=RESET_IP_LIMIT,
        window_seconds=RESET_IP_WINDOW,
    )

    with engine.begin() as connection:
        token_row = consume_token(
            connection,
            token=request.token,
            purpose="password_reset",
        )
        updated = connection.execute(
            text(
                "UPDATE users SET password_hash = :password_hash "
                "WHERE id = :user_id RETURNING id"
            ),
            {
                "password_hash": hash_password(request.new_password),
                "user_id": token_row["user_id"],
            },
        ).scalar_one_or_none()

        if updated is None:
            raise HTTPException(status_code=400, detail="User not found")

        # A reset signs every device out, including the current one.
        connection.execute(
            text("DELETE FROM sessions WHERE user_id = :user_id"),
            {"user_id": token_row["user_id"]},
        )
        connection.execute(
            text(
                "UPDATE user_tokens SET used_at = NOW() "
                "WHERE user_id = :user_id "
                "AND purpose = 'password_reset' "
                "AND used_at IS NULL"
            ),
            {"user_id": token_row["user_id"]},
        )

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"message": "Password updated. Please sign in again."}


@router.post("/password/change")
def change_password(
    request: PasswordChange,
    response: Response,
    http_request: Request,
    user=Depends(get_current_user),
):
    enforce(
        f"password-change:user:{user['id']}",
        limit=SENSITIVE_ACCOUNT_LIMIT,
        window_seconds=SENSITIVE_ACCOUNT_WINDOW,
    )

    with engine.begin() as connection:
        row = connection.execute(
            text(
                "SELECT password_hash FROM users "
                "WHERE id = :user_id FOR UPDATE"
            ),
            {"user_id": user["id"]},
        ).mappings().one_or_none()

        if row is None:
            raise HTTPException(status_code=404, detail="User not found")

        if not verify_password(request.current_password, row["password_hash"]):
            raise HTTPException(
                status_code=400,
                detail="Current password is incorrect",
            )

        if verify_password(request.new_password, row["password_hash"]):
            raise HTTPException(
                status_code=400,
                detail="New password must differ from the current one",
            )

        connection.execute(
            text(
                "UPDATE users SET password_hash = :password_hash "
                "WHERE id = :user_id"
            ),
            {
                "password_hash": hash_password(request.new_password),
                "user_id": user["id"],
            },
        )
        connection.execute(
            text("DELETE FROM sessions WHERE user_id = :user_id"),
            {"user_id": user["id"]},
        )
        connection.execute(
            text(
                "UPDATE user_tokens SET used_at = NOW() "
                "WHERE user_id = :user_id "
                "AND purpose = 'password_reset' "
                "AND used_at IS NULL"
            ),
            {"user_id": user["id"]},
        )

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"message": "Password changed. Please sign in again."}


@router.get("/email-change/availability", dependencies=[Depends(require_regular_mode)])
def email_change_availability(
    email: str,
    user=Depends(get_current_user),
):
    normalized = email.strip().lower()
    if "@" not in normalized:
        raise HTTPException(status_code=422, detail="Invalid email")

    with engine.connect() as connection:
        taken = connection.execute(
            text(
                "SELECT 1 FROM users "
                "WHERE LOWER(email) = LOWER(:email) AND id <> :user_id"
            ),
            {"email": normalized, "user_id": user["id"]},
        ).scalar_one_or_none()

    return {"email": normalized, "available": taken is None}


@router.post("/email-change/request", status_code=202)
def request_email_change(
    request: EmailChangeRequest,
    http_request: Request,
    user=Depends(get_current_user),
):
    enforce(
        f"email-change:user:{user['id']}",
        limit=SENSITIVE_ACCOUNT_LIMIT,
        window_seconds=SENSITIVE_ACCOUNT_WINDOW,
    )
    new_email = str(request.new_email).strip().lower()

    with engine.begin() as connection:
        row = connection.execute(
            text(
                "SELECT email, password_hash, language FROM users "
                "WHERE id = :user_id FOR UPDATE"
            ),
            {"user_id": user["id"]},
        ).mappings().one_or_none()

        if row is None:
            raise HTTPException(status_code=404, detail="User not found")

        if not verify_password(request.current_password, row["password_hash"]):
            raise HTTPException(
                status_code=400,
                detail="Current password is incorrect",
            )

        if row["email"].strip().lower() == new_email:
            raise HTTPException(
                status_code=400,
                detail="New email matches the current one",
            )

        taken = connection.execute(
            text(
                "SELECT 1 FROM users "
                "WHERE LOWER(email) = LOWER(:email) AND id <> :user_id"
            ),
            {"email": new_email, "user_id": user["id"]},
        ).scalar_one_or_none()

        if taken is not None:
            raise HTTPException(status_code=409, detail="Email is already in use")

        token = issue_token(
            connection,
            user_id=user["id"],
            purpose="email_change",
            new_email=new_email,
        )
        language = row["language"]

    content = email_change_email(token, new_email, language)
    try:
        send_email(
            to=new_email,
            subject=content.subject,
            text=content.text,
        )
    except MailDeliveryError:
        raise HTTPException(
            status_code=503,
            detail="Email delivery is not configured",
        )

    return {
        "message": "Confirmation email sent to the new address",
        "new_email": new_email,
    }


@router.post("/email-change/confirm")
def confirm_email_change(
    request: EmailChangeConfirm,
    response: Response,
    http_request: Request,
):
    enforce(
        f"email-change-confirm:ip:{client_ip(http_request)}",
        limit=RESET_IP_LIMIT,
        window_seconds=RESET_IP_WINDOW,
    )

    try:
        with engine.begin() as connection:
            token_row = consume_token(
                connection,
                token=request.token,
                purpose="email_change",
            )
            new_email = token_row["new_email"]
            if not new_email:
                raise HTTPException(status_code=400, detail="Invalid token")

            locked = connection.execute(
                text("SELECT id FROM users WHERE id = :user_id FOR UPDATE"),
                {"user_id": token_row["user_id"]},
            ).scalar_one_or_none()

            if locked is None:
                raise HTTPException(status_code=400, detail="User not found")

            taken = connection.execute(
                text(
                    "SELECT 1 FROM users "
                    "WHERE LOWER(email) = LOWER(:email) AND id <> :user_id"
                ),
                {"email": new_email, "user_id": token_row["user_id"]},
            ).scalar_one_or_none()

            if taken is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Email is already in use",
                )

            connection.execute(
                text(
                    "UPDATE users SET email = :email, email_verified_at = NOW() "
                    "WHERE id = :user_id"
                ),
                {"email": new_email, "user_id": token_row["user_id"]},
            )
            connection.execute(
                text("DELETE FROM sessions WHERE user_id = :user_id"),
                {"user_id": token_row["user_id"]},
            )
            connection.execute(
                text(
                    "UPDATE user_tokens SET used_at = NOW() "
                    "WHERE user_id = :user_id "
                    "AND purpose = 'email_change' "
                    "AND used_at IS NULL"
                ),
                {"user_id": token_row["user_id"]},
            )
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Email is already in use")

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"message": "Email updated. Please sign in again."}


@router.post("/logout-all")
def logout_all(
    response: Response,
    user=Depends(get_current_user),
):
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM sessions WHERE user_id = :user_id"),
            {"user_id": user["id"]},
        )

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"message": "Signed out on all devices"}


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
