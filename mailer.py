"""SMTP delivery with a development-only console fallback."""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

from demo_mode import is_demo_mode

logger = logging.getLogger(__name__)


class MailDeliveryError(RuntimeError):
    """Raised when an email cannot be delivered."""


def environment() -> str:
    return os.getenv("ENVIRONMENT", "development").strip().lower()


def is_development() -> bool:
    return environment() not in {"production", "prod"}


def _smtp_settings() -> dict[str, object] | None:
    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        return None

    port_raw = os.getenv("SMTP_PORT", "587").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 587

    return {
        "host": host,
        "port": port,
        "user": os.getenv("SMTP_USER", "").strip(),
        "password": os.getenv("SMTP_PASSWORD", ""),
        "sender": os.getenv("SMTP_FROM", "").strip()
        or os.getenv("SMTP_USER", "").strip()
        or "no-reply@clientflow.local",
        "use_ssl": os.getenv("SMTP_SSL", "false").strip().lower()
        in {"1", "true", "yes", "on"},
        "use_tls": os.getenv("SMTP_TLS", "true").strip().lower()
        in {"1", "true", "yes", "on"},
    }


def validate_mail_settings() -> None:
    if not is_demo_mode() and not is_development() and (
        not os.getenv("SMTP_HOST", "").strip() or not os.getenv("SMTP_FROM", "").strip()
    ):
        raise RuntimeError("Production SMTP requires SMTP_HOST and SMTP_FROM")


def send_email(*, to: str, subject: str, text: str) -> None:
    """Send a transactional message using SMTP."""

    if is_demo_mode():
        raise MailDeliveryError("Email is disabled in demo mode")

    settings = _smtp_settings()

    if settings is None:
        if not is_development():
            raise MailDeliveryError("SMTP is not configured")
        logger.info("Development email to %s\nSubject: %s\n%s", to, subject, text)
        return

    message = EmailMessage()
    message["From"] = str(settings["sender"])
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)

    try:
        if settings["use_ssl"]:
            with smtplib.SMTP_SSL(
                str(settings["host"]),
                int(settings["port"]),
                timeout=15,
                context=ssl.create_default_context(),
            ) as client:
                if settings["user"]:
                    client.login(str(settings["user"]), str(settings["password"]))
                client.send_message(message)
        else:
            with smtplib.SMTP(
                str(settings["host"]),
                int(settings["port"]),
                timeout=15,
            ) as client:
                if settings["use_tls"]:
                    client.starttls(context=ssl.create_default_context())
                if settings["user"]:
                    client.login(str(settings["user"]), str(settings["password"]))
                client.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("SMTP delivery failed (%s)", type(exc).__name__)
        raise MailDeliveryError("SMTP delivery failed") from None
