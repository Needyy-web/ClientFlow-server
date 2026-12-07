import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

load_dotenv()

POSTGRES_URL_SCHEMES = {"postgres", "postgresql", "postgresql+psycopg"}
SSL_MODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
TLS_REQUIRED_MODES = {"require", "verify-ca", "verify-full"}


def load_database_url() -> URL:
    configured_url = os.getenv("DATABASE_URL", "").strip()
    if configured_url:
        try:
            url = make_url(configured_url)
        except (ArgumentError, ValueError):
            raise RuntimeError("DATABASE_URL must be a valid PostgreSQL URL") from None
        if url.drivername not in POSTGRES_URL_SCHEMES or not all(
            (url.username, url.host, url.database)
        ):
            raise RuntimeError("DATABASE_URL must name a PostgreSQL user, host and database")
        url = url.set(drivername="postgresql+psycopg")

        production = os.getenv("ENVIRONMENT", "development").strip().lower() in {"production", "prod"}
        if production:
            mode = url.query.get("sslmode", "verify-full")
            if mode not in TLS_REQUIRED_MODES:
                raise RuntimeError("Production DATABASE_URL must require PostgreSQL TLS")
            url = url.update_query_dict({"sslmode": mode})
    else:
        ssl_options = {
            parameter: value
            for parameter, variable in (("sslmode", "DB_SSLMODE"), ("sslrootcert", "DB_SSLROOTCERT"))
            if (value := os.getenv(variable))
        }
        url = URL.create(
            drivername="postgresql+psycopg",
            username=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD"),
            host=os.getenv("DB_HOST"),
            port=int(os.getenv("DB_PORT", "5432")),
            database=os.getenv("DB_NAME"),
            query=ssl_options,
        )

    mode = url.query.get("sslmode")
    if mode is not None and mode not in SSL_MODES:
        raise RuntimeError("Invalid PostgreSQL sslmode")
    if mode == "verify-full" and "sslrootcert" not in url.query:
        url = url.update_query_dict({"sslrootcert": os.getenv("PGSSLROOTCERT") or "system"})
    return url


database_url = load_database_url()
engine = create_engine(database_url, pool_pre_ping=True, hide_parameters=True)
