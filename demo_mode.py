"""Deployment settings for the read-only public demo."""

import os
from collections.abc import Mapping

from fastapi import HTTPException

DEMO_EMAIL = "demo@example.com"
DEMO_ORGANIZATION = "ClientFlow Demo"
DEMO_SESSION_WRITES = {"/auth/login", "/auth/demo-login", "/auth/logout"}


def is_demo_mode() -> bool:
    return os.getenv("DEMO_MODE", "").strip().lower() == "true"


def demo_password() -> str:
    password = os.getenv("DEMO_PASSWORD", "")
    if not 12 <= len(password.encode("utf-8")) <= 72:
        raise RuntimeError("DEMO_PASSWORD must be 12–72 UTF-8 bytes")
    return password


def is_demo_account(user: Mapping) -> bool:
    return (
        user["email"] == DEMO_EMAIL
        and user["role"] == "Employee"
        and user["organization_name"] == DEMO_ORGANIZATION
        and user["email_verified_at"] is not None
    )


def require_regular_mode() -> None:
    if is_demo_mode():
        raise HTTPException(status_code=403, detail="Unavailable in demo mode")
