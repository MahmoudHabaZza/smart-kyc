"""ASGI entrypoint for the Smart e-KYC Platform API."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from starlette.middleware.base import BaseHTTPMiddleware

from app import __version__
from app.ai.registry import warm_up_providers
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.health import router as health_router
from app.core.logging import configure_logging, get_logger
from app.db.session import engine
from app.modules.admin.router import router as admin_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.client.router import bank_router, client_router
from app.modules.decisions.router import router as decisions_router
from app.modules.review.router import router as review_router
from app.modules.signing.keys import warm_up_signing_keys
from app.modules.signing.router import router as signing_router

settings = get_settings()
log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialise shared clients on startup and release them on shutdown."""
    configure_logging(settings)
    # Fail startup on a refused mock provider or bad registry entry before any
    # request can dispatch AI work. Cached once per API process.
    warm_up_providers()
    # Refuse to serve requests with a missing/malformed key ring or unknown kid.
    warm_up_signing_keys()
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    log.info("api.started", environment=settings.environment, version=__version__)
    try:
        yield
    finally:
        redis_client = cast("Redis", app.state.redis)
        await redis_client.aclose()
        await engine.dispose()
        log.info("api.stopped")


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    description="AI-powered remote identity verification for banks (Egyptian national ID).",
    debug=settings.debug,
    lifespan=lifespan,
)

register_exception_handlers(app)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if (
            request.headers.get("authorization") or request.headers.get("x-api-key")
        ) and "json" in response.headers.get("content-type", ""):
            response.headers["Cache-Control"] = "no-store"
        return cast(Response, response)


app.add_middleware(SecurityHeadersMiddleware)
if settings.cors_allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(audit_router)
app.include_router(admin_router)
app.include_router(signing_router)
app.include_router(bank_router)
app.include_router(decisions_router)
app.include_router(client_router)
app.include_router(review_router)
