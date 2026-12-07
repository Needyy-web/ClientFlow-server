"""FastAPI application entry point."""

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from database import engine
from demo_mode import DEMO_SESSION_WRITES, demo_password, is_demo_mode
from mailer import is_development, validate_mail_settings

from organization_cleanup import (
    CLEANUP_INTERVAL_SECONDS,
    purge_expired_organizations,
)
from routers.auth import router as auth_router
from routers.companies import router as companies_router
from routers.dashboard import router as dashboard_router
from routers.invitations import router as invitations_router
from routers.notifications import router as notifications_router
from routers.orders import router as orders_router
from routers.organizations import router as organizations_router
from routers.preferences import router as preferences_router
from routers.profile import router as profile_router
from routers.settings import router as settings_router
from routers.users import router as users_router

logger = logging.getLogger(__name__)

DOCS_ENABLED = os.getenv("ENABLE_API_DOCS", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

async def _cleanup_loop() -> None:
    while True:
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(purge_expired_organizations)
        except Exception:
            logger.exception("Scheduled organization cleanup failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_production_settings()
    if is_demo_mode():
        yield
        return
    # Remove overdue workspaces as soon as the API starts, then every 6 hours.
    try:
        await asyncio.to_thread(purge_expired_organizations)
    except Exception:
        logger.exception("Startup organization cleanup failed")

    cleanup_task = asyncio.create_task(_cleanup_loop())
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task


app = FastAPI(
    docs_url="/docs" if DOCS_ENABLED else None,
    redoc_url="/redoc" if DOCS_ENABLED else None,
    openapi_url="/openapi.json" if DOCS_ENABLED else None,
    lifespan=lifespan,
)

origins = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS",
        "http://localhost:3000",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def validate_production_settings() -> None:
    validate_mail_settings()
    if is_demo_mode():
        demo_password()
    if is_development():
        return
    required = ["FRONTEND_ORIGINS", "FRONTEND_URL"]
    if not os.getenv("DATABASE_URL", "").strip():
        required.extend(("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD"))
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if missing:
        raise RuntimeError(f"Missing production settings: {', '.join(missing)}")
    frontend = os.environ["FRONTEND_URL"].rstrip("/")
    for origin in [*origins, frontend]:
        url = urlsplit(origin)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
            raise RuntimeError("Production frontend origins must be HTTPS origins without paths")
    if frontend not in origins:
        raise RuntimeError("FRONTEND_URL must be listed in FRONTEND_ORIGINS")


class SensitiveAccessLogFilter(logging.Filter):
    """Exclude query parameters and bearer links from access logs."""

    _token_path = re.compile(r"(/(?:invitations|register|verify-email|reset-password|confirm-email)/)[^/\s?]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._redact(value) for value in record.args)
        elif isinstance(record.args, dict):
            record.args = {
                key: self._redact(value)
                for key, value in record.args.items()
            }
        return True

    @classmethod
    def _redact(cls, value):
        if not isinstance(value, str) or not value.startswith("/"):
            return value
        return cls._token_path.sub(r"\1[redacted]", value.partition("?")[0])


logging.getLogger("uvicorn.access").addFilter(SensitiveAccessLogFilter())


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    origin = request.headers.get("origin")
    writes = request.method not in {"GET", "HEAD", "OPTIONS"}
    if writes and (
        (origin is not None and origin not in origins)
        or (origin is None and request.headers.get("sec-fetch-site") == "cross-site")
    ):
        response = JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
    elif is_demo_mode() and writes and (
        request.method != "POST" or request.url.path not in DEMO_SESSION_WRITES
    ):
        response = JSONResponse({"detail": "Unavailable in demo mode"}, status_code=403)
    else:
        response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault(
        "Content-Security-Policy",
        "frame-ancestors 'none'",
    )
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=()",
    )

    if not is_development() or request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")

    if request.url.path != "/":
        response.headers["Cache-Control"] = "private, no-store"

    return response


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    # Keep Pydantic input and context out of replies, especially for passwords.
    details = [
        {"loc": error["loc"], "type": error["type"], "msg": error["msg"]}
        for error in exc.errors()
    ]
    return JSONResponse({"detail": details}, status_code=422)


@app.get("/health/ready")
def readiness():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM notifications LIMIT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}


@app.get("/")
def read_root():
    return {"message": "FastAPI server is running"}


app.include_router(orders_router)
app.include_router(companies_router)
app.include_router(dashboard_router)
app.include_router(organizations_router)
app.include_router(auth_router)
# Register /users/me before /users/{user_id}; otherwise DELETE /users/me is
# captured by the role-management route.
app.include_router(profile_router)
app.include_router(users_router)
app.include_router(preferences_router)
app.include_router(settings_router)
app.include_router(invitations_router)
app.include_router(notifications_router)
