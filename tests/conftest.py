"""Integration-test fixtures.

Tests run against a real PostgreSQL database because the application uses
database-level locking and constraints. The database name must end with
``_test`` and is recreated from ``migrations/000_base_schema.sql`` plus all
numbered migrations on every session.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")

BASE_DB_NAME = os.environ["DB_NAME"]
TEST_DB_NAME = os.environ.get("TEST_DB_NAME", f"{BASE_DB_NAME}_test")
if not TEST_DB_NAME.endswith("_test"):
    raise RuntimeError("TEST_DB_NAME must end with '_test' to protect dev data")
if TEST_DB_NAME == BASE_DB_NAME:
    raise RuntimeError("TEST_DB_NAME must differ from DB_NAME")

# database.py reads these at import time, so override before importing the app.
os.environ["DB_NAME"] = TEST_DB_NAME
os.environ.setdefault("ENVIRONMENT", "test")

from fastapi.testclient import TestClient  # noqa: E402

from database import engine  # noqa: E402
from main import app  # noqa: E402
from rate_limit import limiter  # noqa: E402


def _admin_engine():
    return create_engine(
        URL.create(
            drivername="postgresql+psycopg",
            username=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            host=os.environ["DB_HOST"],
            port=int(os.environ["DB_PORT"]),
            database="postgres",
        ),
        isolation_level="AUTOCOMMIT",
    )


def _ensure_database() -> None:
    admin = _admin_engine()
    with admin.connect() as connection:
        exists = connection.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": TEST_DB_NAME},
        ).scalar_one_or_none()
        if exists is None:
            if not re.fullmatch(r"[A-Za-z0-9_]+", TEST_DB_NAME):
                raise RuntimeError("Unsafe test database name")
            connection.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}"'))
    admin.dispose()


def _reset_schema() -> None:
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))


def _apply_migrations() -> None:
    files = sorted((ROOT / "migrations").glob("*.sql"))
    # 000 already contains the final state produced by 001 and 002.
    files = [
        path
        for path in files
        if path.name.startswith("000_")
        or int(path.name.split("_", 1)[0]) >= 3
    ]
    with engine.begin() as connection:
        for path in files:
            connection.exec_driver_sql(path.read_text(encoding="utf-8"))
            # pg_dump resets search_path to an empty value.
            connection.exec_driver_sql("SET search_path TO public")


@pytest.fixture(scope="session", autouse=True)
def database_schema():
    _ensure_database()
    _reset_schema()
    _apply_migrations()
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_database(database_schema):
    limiter._events.clear()  # noqa: SLF001 - test isolation
    yield
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE activities, attachments, comments, orders, "
                "client_companies, invitations, sessions, users, organizations "
                "RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
