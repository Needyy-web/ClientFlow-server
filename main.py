"""FastAPI application entry point."""

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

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

SENSITIVE_PATH_PREFIXES = (
    "/auth",
    "/invitations",
    "/users",
    "/organizations",
    "/orders",
    "/client_companies",
)


class InvitationTokenFilter(logging.Filter):
    """Keep invitation tokens out of access logs."""

    _token_path = re.compile(r"(/invitations/)([^/\s?]+)")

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
        if not isinstance(value, str):
            return value
        return cls._token_path.sub(r"\1[redacted]", value)


logging.getLogger("uvicorn.access").addFilter(InvitationTokenFilter())


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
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

    response.headers.setdefault(
        "Strict-Transport-Security",
        "max-age=31536000; includeSubDomains",
    )

    if request.url.path.startswith(SENSITIVE_PATH_PREFIXES):
        response.headers.setdefault("Cache-Control", "no-store")

    return response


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
