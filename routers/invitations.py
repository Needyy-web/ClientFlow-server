"""Employee invitation endpoints."""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import engine
from demo_mode import require_regular_mode
from dependencies import get_current_user, require_admin
from emails import invitation_email
from mailer import MailDeliveryError, send_email
from rate_limit import client_ip, enforce
from schemas.invitations import InvitationAccept, InvitationCreate
from security import (
    create_session,
    generate_token,
    hash_password,
    hash_token,
    session_cookie_secure,
    set_session_cookie,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/invitations", tags=["Invitations"], dependencies=[Depends(require_regular_mode)],
)

INVITATION_TTL = timedelta(days=7)

CREATE_LIMIT = 100
CREATE_WINDOW = 3600
LOOKUP_LIMIT = 120
LOOKUP_WINDOW = 60
ACCEPT_IP_LIMIT = 60
ACCEPT_IP_WINDOW = 60
ACCEPT_TOKEN_LIMIT = 20
ACCEPT_TOKEN_WINDOW = 300


@router.get("")
def get_invitations(user=Depends(require_admin)):
    with engine.connect() as connection:
        query = text(
            "SELECT id, email, expires_at, created_at, "
            "expires_at <= NOW() AS is_expired "
            "FROM invitations "
            "WHERE organization_id = :organization_id "
            "AND revoked_at IS NULL "
            "ORDER BY created_at DESC, id DESC"
        )
        result = connection.execute(
            query,
            {"organization_id": user["organization_id"]},
        )
        invitations = result.mappings().all()

        return [dict(invitation) for invitation in invitations]


@router.post("")
def create_invitation(
    invitation: InvitationCreate,
    request: Request,
    user=Depends(require_admin),
):
    enforce(
        f"invitation:create:{user['id']}",
        limit=CREATE_LIMIT,
        window_seconds=CREATE_WINDOW,
    )
    email = str(invitation.email).strip().lower()

    try:
        with engine.begin() as connection:
            # Serialize revoke+insert for this email so concurrent requests
            # cannot leave more than one active invitation.
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key)::bigint)"),
                {"key": f"invitation:{user['organization_id']}:{email}"},
            )

            existing_user = connection.execute(
                text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email)"),
                {"email": email},
            ).scalar_one_or_none()

            if existing_user is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Email already registered",
                )

            connection.execute(
                text(
                    "UPDATE invitations "
                    "SET revoked_at = NOW() "
                    "WHERE organization_id = :organization_id "
                    "AND LOWER(email) = LOWER(:email) "
                    "AND revoked_at IS NULL"
                ),
                {
                    "organization_id": user["organization_id"],
                    "email": email,
                },
            )

            token = generate_token()
            query = text(
                "INSERT INTO invitations "
                "(organization_id, email, role, token_hash, expires_at) "
                "VALUES (:organization_id, :email, 'Employee', :token_hash, :expires_at) "
                "RETURNING id, email, expires_at, created_at"
            )
            result = connection.execute(
                query,
                {
                    "organization_id": user["organization_id"],
                    "email": email,
                    "token_hash": hash_token(token),
                    "expires_at": datetime.now(timezone.utc) + INVITATION_TTL,
                },
            )
            created_invitation = result.mappings().one()

            organization_name = connection.execute(
                text("SELECT name FROM organizations WHERE id = :id"),
                {"id": user["organization_id"]},
            ).scalar_one()
    except IntegrityError:
        raise HTTPException(
            status_code=409,
            detail="Invitation already exists",
        )

    content = invitation_email(
        token,
        organization_name,
        user.get("language", "ru"),
    )
    try:
        send_email(
            to=email,
            subject=content.subject,
            text=content.text,
        )
    except MailDeliveryError:
        # The invitation is valid even when SMTP is unavailable; the admin can
        # still copy the returned link from the dialog.
        logger.exception("Could not deliver invitation email")

    return {**dict(created_invitation), "token": token}


@router.delete("/{invitation_id}")
def revoke_invitation(invitation_id: int, user=Depends(require_admin)):
    with engine.begin() as connection:
        query = text(
            "UPDATE invitations "
            "SET revoked_at = NOW() "
            "WHERE id = :id "
            "AND organization_id = :organization_id "
            "AND revoked_at IS NULL "
            "RETURNING id, email"
        )
        result = connection.execute(
            query,
            {
                "id": invitation_id,
                "organization_id": user["organization_id"],
            },
        )
        revoked_invitation = result.mappings().one_or_none()

        if revoked_invitation is None:
            raise HTTPException(status_code=404, detail="Invitation not found")

        return dict(revoked_invitation)


@router.get("/{token}")
def get_invitation(token: str, request: Request):
    enforce(
        f"invitation:lookup:{client_ip(request)}",
        limit=LOOKUP_LIMIT,
        window_seconds=LOOKUP_WINDOW,
    )
    token_hash = hash_token(token)

    with engine.connect() as connection:
        query = text(
            "SELECT invitations.id, invitations.email, invitations.expires_at, "
            "organizations.name AS organization_name "
            "FROM invitations "
            "JOIN organizations "
            "ON organizations.id = invitations.organization_id "
            "WHERE invitations.token_hash = :token_hash "
            "AND invitations.revoked_at IS NULL "
            "AND invitations.expires_at > NOW()"
        )
        result = connection.execute(query, {"token_hash": token_hash})
        invitation = result.mappings().one_or_none()

        if invitation is None:
            raise HTTPException(
                status_code=404,
                detail="Invitation not found or expired",
            )

        return dict(invitation)


@router.post("/{token}/join")
def join_invitation_with_existing_account(
    token: str,
    user=Depends(get_current_user),
):
    """Join an organization from an existing, verified account."""

    enforce(
        f"invitation:join:{user['id']}",
        limit=ACCEPT_IP_LIMIT,
        window_seconds=ACCEPT_IP_WINDOW,
    )
    token_hash = hash_token(token)

    with engine.begin() as connection:
        invitation = connection.execute(
            text(
                "SELECT id, organization_id, email "
                "FROM invitations "
                "WHERE token_hash = :token_hash "
                "AND revoked_at IS NULL "
                "AND expires_at > NOW() "
                "FOR UPDATE"
            ),
            {"token_hash": token_hash},
        ).mappings().one_or_none()

        if invitation is None:
            raise HTTPException(
                status_code=404,
                detail="Invitation not found or expired",
            )

        locked_user = connection.execute(
            text(
                "SELECT id, email, organization_id, email_verified_at "
                "FROM users WHERE id = :user_id FOR UPDATE"
            ),
            {"user_id": user["id"]},
        ).mappings().one_or_none()

        if locked_user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        if locked_user["organization_id"] is not None:
            raise HTTPException(
                status_code=409,
                detail="User already belongs to an organization",
            )

        if locked_user["email_verified_at"] is None:
            raise HTTPException(
                status_code=403,
                detail="Email is not verified",
            )

        if locked_user["email"].strip().lower() != invitation["email"].strip().lower():
            raise HTTPException(
                status_code=403,
                detail="Invitation email does not match the account",
            )

        connection.execute(
            text(
                "UPDATE users "
                "SET organization_id = :organization_id, role = 'Employee', "
                "organization_joined_at = NOW() "
                "WHERE id = :user_id"
            ),
            {
                "organization_id": invitation["organization_id"],
                "user_id": locked_user["id"],
            },
        )
        connection.execute(
            text("DELETE FROM invitations WHERE id = :id"),
            {"id": invitation["id"]},
        )

        organization_name = connection.execute(
            text("SELECT name FROM organizations WHERE id = :id"),
            {"id": invitation["organization_id"]},
        ).scalar_one()

    return {
        "message": "Joined organization",
        "organization_id": invitation["organization_id"],
        "organization_name": organization_name,
    }


@router.post("/{token}/accept")
def accept_invitation(
    token: str,
    payload: InvitationAccept,
    response: Response,
    request: Request,
):
    enforce(
        f"invitation:accept:{client_ip(request)}",
        limit=ACCEPT_IP_LIMIT,
        window_seconds=ACCEPT_IP_WINDOW,
    )
    token_hash = hash_token(token)
    enforce(
        f"invitation:accept-token:{token_hash}",
        limit=ACCEPT_TOKEN_LIMIT,
        window_seconds=ACCEPT_TOKEN_WINDOW,
    )

    try:
        with engine.begin() as connection:
            query = text(
                "SELECT id, organization_id, email "
                "FROM invitations "
                "WHERE token_hash = :token_hash "
                "AND revoked_at IS NULL "
                "AND expires_at > NOW() "
                "FOR UPDATE"
            )
            result = connection.execute(query, {"token_hash": token_hash})
            invitation = result.mappings().one_or_none()

            if invitation is None:
                raise HTTPException(
                    status_code=404,
                    detail="Invitation not found or expired",
                )

            email = invitation["email"].strip().lower()
            existing_user = connection.execute(
                text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email)"),
                {"email": email},
            ).scalar_one_or_none()

            if existing_user is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Email already registered",
                )

            insert_user = text(
                "INSERT INTO users "
                "(name, email, password_hash, organization_id, role, "
                "email_verified_at, organization_joined_at, language) "
                "VALUES (:name, :email, :password_hash, :organization_id, "
                "'Employee', NOW(), NOW(), :language) "
                "RETURNING id, name, email, role"
            )
            result = connection.execute(
                insert_user,
                {
                    "name": payload.name,
                    "email": email,
                    "password_hash": hash_password(payload.password),
                    "language": payload.language,
                    "organization_id": invitation["organization_id"],
                },
            )
            created_user = result.mappings().one()

            connection.execute(
                text("DELETE FROM invitations WHERE id = :id"),
                {"id": invitation["id"]},
            )

            session_token = create_session(connection, created_user["id"])
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Email already registered")

    set_session_cookie(
        response,
        session_token,
        secure=session_cookie_secure(request),
    )
    return {
        "message": "Registered successfully",
        "user_id": created_user["id"],
    }
