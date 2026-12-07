import httpx
import pytest

from database import load_database_url
from mailer import MailDeliveryError, send_email
from main import validate_production_settings


def test_managed_database_url_takes_precedence_and_preserves_tls(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DB_HOST", "legacy")
    monkeypatch.setenv("DB_PORT", "unused")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://crm:p%40ss@managed.example:5432/clientflow"
        "?sslmode=verify-full&sslrootcert=%2Fetc%2Fdb-ca.pem&connect_timeout=5",
    )

    url = load_database_url()

    assert url.drivername == "postgresql+psycopg"
    assert (url.host, url.port, url.database, url.password) == ("managed.example", 5432, "clientflow", "p@ss")
    assert dict(url.query) == {
        "sslmode": "verify-full", "sslrootcert": "/etc/db-ca.pem", "connect_timeout": "5",
    }


def test_managed_database_defaults_to_verified_tls_with_system_ca(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "prod")
    monkeypatch.delenv("PGSSLROOTCERT", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://crm@managed.example/clientflow")

    url = load_database_url()

    assert url.drivername == "postgresql+psycopg"
    assert dict(url.query) == {"sslmode": "verify-full", "sslrootcert": "system"}


def test_production_dsn_rejects_unencrypted_fallback(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://crm@managed.example/clientflow?sslmode=prefer")

    with pytest.raises(RuntimeError, match="must require PostgreSQL TLS"):
        load_database_url()


def test_invalid_dsn_error_omits_credentials(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://crm:sensitive@managed.example:invalid/clientflow")

    with pytest.raises(RuntimeError, match="must be a valid PostgreSQL URL") as error:
        load_database_url()

    assert "sensitive" not in str(error.value)
    assert error.value.__suppress_context__


def test_split_database_variables_remain_available(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("DB_HOST", "db")
    monkeypatch.setenv("DB_NAME", "local")
    monkeypatch.setenv("DB_USER", "crm")
    monkeypatch.setenv("DB_PASSWORD", "local-password")
    monkeypatch.delenv("DB_PORT", raising=False)
    monkeypatch.setenv("DB_SSLMODE", "disable")

    url = load_database_url()

    assert (url.host, url.port, url.database) == ("db", 5432, "local")
    assert (url.username, url.password) == ("crm", "local-password")
    assert url.query["sslmode"] == "disable"


def test_production_validation_accepts_dsn_and_https_mail(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://crm@managed.example/clientflow?sslmode=verify-full")
    monkeypatch.setenv("FRONTEND_URL", "https://frontend.example")
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://frontend.example")
    monkeypatch.setattr("main.origins", ["https://frontend.example"])
    monkeypatch.setenv("MAIL_TRANSPORT", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("RESEND_FROM", "ClientFlow <mail@example.com>")
    for key in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD", "SMTP_HOST", "SMTP_FROM"):
        monkeypatch.delenv(key, raising=False)

    validate_production_settings()

    monkeypatch.delenv("RESEND_API_KEY")
    with pytest.raises(RuntimeError, match="RESEND_API_KEY"):
        validate_production_settings()


def test_production_validation_preserves_smtp_with_split_database_settings(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("DB_HOST", "db")
    monkeypatch.setenv("DB_NAME", "clientflow")
    monkeypatch.setenv("DB_USER", "clientflow")
    monkeypatch.setenv("DB_PASSWORD", "local-password")
    monkeypatch.setenv("FRONTEND_URL", "https://frontend.example")
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://frontend.example")
    monkeypatch.setattr("main.origins", ["https://frontend.example"])
    monkeypatch.delenv("MAIL_TRANSPORT", raising=False)
    monkeypatch.setenv("SMTP_HOST", "mail")
    monkeypatch.setenv("SMTP_FROM", "mail@example.com")

    validate_production_settings()

    monkeypatch.delenv("DB_PASSWORD")
    with pytest.raises(RuntimeError, match="DB_PASSWORD"):
        validate_production_settings()


def test_resend_transports_plain_text_over_https(monkeypatch):
    monkeypatch.setenv("MAIL_TRANSPORT", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("RESEND_FROM", "ClientFlow <mail@example.com>")

    def post(url, **options):
        assert url == "https://api.resend.com/emails"
        assert options["headers"] == {"Authorization": "Bearer test-key"}
        assert options["follow_redirects"] is False
        assert options["timeout"] == 15
        assert options["json"] == {
            "from": "ClientFlow <mail@example.com>",
            "to": ["employee@example.com"],
            "subject": "Verify",
            "text": "Single-use link",
        }
        return httpx.Response(200, json={"id": "test-message"})

    monkeypatch.setattr("mailer.httpx.post", post)
    send_email(to="employee@example.com", subject="Verify", text="Single-use link")


@pytest.mark.parametrize("failure", [302, 429, httpx.ConnectError("private network detail")])
def test_resend_failures_omit_sensitive_data(monkeypatch, caplog, failure):
    monkeypatch.setenv("MAIL_TRANSPORT", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("RESEND_FROM", "mail@example.com")

    def post(*args, **options):
        if isinstance(failure, Exception):
            raise failure
        return httpx.Response(failure, text="private provider detail")

    monkeypatch.setattr("mailer.httpx.post", post)
    with pytest.raises(MailDeliveryError, match="Resend delivery failed"):
        send_email(to="employee@example.com", subject="Verify", text="Single-use link")

    for secret in ("employee@example.com", "test-key", "Single-use link", "private"):
        assert secret not in caplog.text


def test_existing_smtp_environment_still_sends_mail(monkeypatch):
    monkeypatch.delenv("MAIL_TRANSPORT", raising=False)
    monkeypatch.setenv("SMTP_HOST", "mail")
    monkeypatch.setenv("SMTP_PORT", "1025")
    monkeypatch.setenv("SMTP_FROM", "mail@example.com")
    monkeypatch.setenv("SMTP_TLS", "false")
    monkeypatch.setenv("SMTP_SSL", "false")
    monkeypatch.delenv("SMTP_USER", raising=False)

    class SMTP:
        def __init__(self, host, port, *, timeout):
            assert (host, port, timeout) == ("mail", 1025, 15)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def send_message(self, message):
            assert message["From"] == "mail@example.com"
            assert message["To"] == "employee@example.com"
            assert message.get_content().strip() == "Single-use link"

    monkeypatch.setattr("mailer.smtplib.SMTP", SMTP)
    send_email(to="employee@example.com", subject="Verify", text="Single-use link")
