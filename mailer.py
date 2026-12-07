"""Transactional mail over SMTP or the Resend HTTPS API."""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

import httpx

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


def _mail_transport() -> str:
    transport = os.getenv("MAIL_TRANSPORT", "smtp").strip().lower()
    if transport not in {"smtp", "resend"}:
        raise RuntimeError("MAIL_TRANSPORT must be smtp or resend")
    return transport


def _resend_credentials() -> tuple[str, str]:
    key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("RESEND_FROM", "").strip()
    if not key or not sender:
        raise RuntimeError("Resend requires RESEND_API_KEY and RESEND_FROM")
    return key, sender


def validate_mail_settings() -> None:
    if _mail_transport() == "resend":
        _resend_credentials()
    elif not is_development() and (
        not os.getenv("SMTP_HOST", "").strip() or not os.getenv("SMTP_FROM", "").strip()
    ):
        raise RuntimeError("Production SMTP requires SMTP_HOST and SMTP_FROM")


def _send_resend(*, to: str, subject: str, text: str) -> None:
    try:
        key, sender = _resend_credentials()
    except RuntimeError:
        raise MailDeliveryError("Resend is not configured") from None

    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {key}"},
            json={"from": sender, "to": [to], "subject": subject, "text": text},
            timeout=15,
            follow_redirects=False,
        )
    except httpx.RequestError as exc:
        logger.error("Resend delivery failed (%s)", type(exc).__name__)
        raise MailDeliveryError("Resend delivery failed") from None

    if not response.is_success:
        logger.error("Resend delivery failed (HTTP %d)", response.status_code)
        raise MailDeliveryError("Resend delivery failed")


def send_email(*, to: str, subject: str, text: str) -> None:
    """Send a transactional message using the configured transport."""

    if _mail_transport() == "resend":
        _send_resend(to=to, subject=subject, text=text)
        return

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
