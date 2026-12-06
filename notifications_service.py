"""In-app and email notifications for real workspace events."""

from __future__ import annotations

import logging

from sqlalchemy import text

from emails import EmailContent, order_assigned_email
from mailer import MailDeliveryError, send_email

logger = logging.getLogger(__name__)


def queue_order_assigned(
    connection,
    *,
    assignee_id: int,
    organization_id: int,
    order_id: int,
    order_title: str,
) -> tuple[str, EmailContent] | None:
    """Store an in-app notification and optionally prepare an email.

    Returns ``(recipient, content)`` when the recipient allows assignment
    emails. The caller sends it after the transaction commits, so SMTP latency
    never holds database locks.
    """

    recipient = connection.execute(
        text(
            "SELECT email, language, notify_email, notify_in_app "
            "FROM users "
            "WHERE id = :user_id AND organization_id = :organization_id"
        ),
        {
            "user_id": assignee_id,
            "organization_id": organization_id,
        },
    ).mappings().one_or_none()

    if recipient is None:
        return None

    language = recipient["language"]

    if recipient["notify_in_app"]:
        if language == "en":
            title = "New order assigned"
            body = f'You have been assigned the order "{order_title}".'
        else:
            title = "Назначен новый заказ"
            body = f"Вам назначен заказ «{order_title}»."
        connection.execute(
            text(
                "INSERT INTO notifications "
                "(user_id, organization_id, order_id, type, title, body) "
                "VALUES (:user_id, :organization_id, :order_id, "
                "'order_assigned', :title, :body)"
            ),
            {
                "user_id": assignee_id,
                "organization_id": organization_id,
                "order_id": order_id,
                "title": title,
                "body": body,
            },
        )

    if recipient["notify_email"]:
        return (
            recipient["email"],
            order_assigned_email(order_title, order_id, language),
        )

    return None


def deliver_notification_email(
    pending: tuple[str, EmailContent] | None,
) -> None:
    """Send a prepared notification without failing the triggering request."""

    if pending is None:
        return

    recipient, content = pending
    try:
        send_email(
            to=recipient,
            subject=content.subject,
            text=content.text,
        )
    except MailDeliveryError:
        logger.exception("Could not deliver notification email")
