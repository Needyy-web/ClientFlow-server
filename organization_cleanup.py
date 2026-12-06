"""Deferred organization deletion, shared by the API and the cleanup job."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import text

from database import engine

logger = logging.getLogger(__name__)

DELETION_GRACE = timedelta(days=30)
CLEANUP_INTERVAL_SECONDS = 6 * 60 * 60
CLEANUP_LOCK_KEY = "clientflow:organization-cleanup"


def purge_organization(connection, organization_id: int) -> dict | None:
    """Delete an organization and its workspace data inside a transaction.

    Employee accounts are preserved: their sessions are revoked, activity and
    comment authors become NULL, and the accounts are detached from the
    organization so the next login leads to onboarding.

    The caller must already hold the transaction. The organization row and its
    members are locked to serialize transfers and concurrent cleanups.
    """

    organization = connection.execute(
        text(
            "SELECT id, name, deletion_requested_at FROM organizations "
            "WHERE id = :organization_id FOR UPDATE"
        ),
        {"organization_id": organization_id},
    ).mappings().one_or_none()

    if organization is None:
        return None

    user_ids = [
        row[0]
        for row in connection.execute(
            text(
                "SELECT id FROM users "
                "WHERE organization_id = :organization_id "
                "ORDER BY id FOR UPDATE"
            ),
            {"organization_id": organization_id},
        ).all()
    ]

    if user_ids:
        connection.execute(
            text("DELETE FROM sessions WHERE user_id = ANY(:user_ids)"),
            {"user_ids": user_ids},
        )
        connection.execute(
            text(
                "DELETE FROM notifications "
                "WHERE organization_id = :organization_id "
                "OR user_id = ANY(:user_ids)"
            ),
            {
                "organization_id": organization_id,
                "user_ids": user_ids,
            },
        )

    # Orders are removed explicitly because the client_company foreign key has
    # no cascade. Comments, activities, attachments and order notifications
    # cascade from orders.
    connection.execute(
        text(
            "DELETE FROM orders WHERE client_company_id IN ("
            "SELECT id FROM client_companies "
            "WHERE organization_id = :organization_id"
            ")"
        ),
        {"organization_id": organization_id},
    )
    connection.execute(
        text(
            "DELETE FROM client_companies "
            "WHERE organization_id = :organization_id"
        ),
        {"organization_id": organization_id},
    )
    connection.execute(
        text("DELETE FROM invitations WHERE organization_id = :organization_id"),
        {"organization_id": organization_id},
    )
    connection.execute(
        text(
            "UPDATE users SET organization_id = NULL, role = NULL, "
            "organization_joined_at = NULL "
            "WHERE organization_id = :organization_id"
        ),
        {"organization_id": organization_id},
    )
    connection.execute(
        text("DELETE FROM organizations WHERE id = :organization_id"),
        {"organization_id": organization_id},
    )

    return {
        "id": organization["id"],
        "name": organization["name"],
        "detached_users": len(user_ids),
    }


def purge_due_organization(connection, organization_id: int) -> dict | None:
    """Purge one organization only when its 30-day grace period has passed."""

    due = connection.execute(
        text(
            "SELECT id FROM organizations "
            "WHERE id = :organization_id "
            "AND deletion_requested_at IS NOT NULL "
            "AND deletion_requested_at <= NOW() - INTERVAL '30 days' "
            "FOR UPDATE"
        ),
        {"organization_id": organization_id},
    ).scalar_one_or_none()

    if due is None:
        return None

    return purge_organization(connection, organization_id)


def purge_expired_organizations(limit: int = 100) -> list[dict]:
    """Purge organizations whose deletion request is older than 30 days.

    At most one worker runs at a time thanks to a PostgreSQL advisory lock.
    Every organization is removed in its own transaction so one failure does
    not block the rest.
    """

    removed: list[dict] = []

    with engine.connect() as lock_connection:
        acquired = lock_connection.execute(
            text("SELECT pg_try_advisory_lock(hashtext(:key))"),
            {"key": CLEANUP_LOCK_KEY},
        ).scalar_one()

        if not acquired:
            return removed

        try:
            organization_ids = [
                row[0]
                for row in lock_connection.execute(
                    text(
                        "SELECT id FROM organizations "
                        "WHERE deletion_requested_at IS NOT NULL "
                        "AND deletion_requested_at <= NOW() - INTERVAL '30 days' "
                        "ORDER BY id "
                        "LIMIT :limit"
                    ),
                    {"limit": limit},
                ).all()
            ]

            for organization_id in organization_ids:
                try:
                    with engine.begin() as connection:
                        result = purge_due_organization(
                            connection,
                            organization_id,
                        )
                    if result is not None:
                        removed.append(result)
                        logger.info(
                            "Purged organization %s (%s), detached users: %s",
                            result["id"],
                            result["name"],
                            result["detached_users"],
                        )
                except Exception:
                    logger.exception(
                        "Could not purge organization %s",
                        organization_id,
                    )
        finally:
            lock_connection.execute(
                text("SELECT pg_advisory_unlock(hashtext(:key))"),
                {"key": CLEANUP_LOCK_KEY},
            )

    return removed


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    removed = purge_expired_organizations()
    if not removed:
        print("No organizations are due for deletion.")
        return
    for organization in removed:
        print(
            f"Deleted organization {organization['id']}: "
            f"{organization['name']} "
            f"(detached users: {organization['detached_users']})"
        )


if __name__ == "__main__":
    main()
