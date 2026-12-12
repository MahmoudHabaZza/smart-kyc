"""Readiness endpoint probing the API's infrastructure dependencies."""

from __future__ import annotations

import asyncio
from enum import StrEnum
from time import perf_counter

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.core.config import get_settings
from app.core.deps import get_redis
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.db.session import get_db_session
from app.modules.audit.service import pending_outbox

log = get_logger(__name__)

router = APIRouter(tags=["ops"])


class ComponentStatus(StrEnum):
    """Status of a single infrastructure component."""

    OK = "ok"
    ERROR = "error"


class OverallStatus(StrEnum):
    """Aggregated API status."""

    OK = "ok"
    DEGRADED = "degraded"


class ComponentHealth(BaseModel):
    """Result of one dependency probe."""

    status: ComponentStatus
    latency_ms: float = Field(ge=0)
    detail: str | None = None


class HealthResponse(BaseModel):
    """Successful health response (an unhealthy API returns the error envelope)."""

    status: OverallStatus
    version: str
    checks: dict[str, ComponentHealth]


async def database_health(session: AsyncSession = Depends(get_db_session)) -> ComponentHealth:
    """Execute a trivial query to verify PostgreSQL connectivity."""
    timeout = get_settings().health_check_timeout_seconds
    started = perf_counter()
    try:
        await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=timeout)
    except (SQLAlchemyError, TimeoutError) as exc:
        log.warning("health.database.failed", error=str(exc))
        return ComponentHealth(
            status=ComponentStatus.ERROR,
            latency_ms=round((perf_counter() - started) * 1000, 2),
            detail=str(exc),
        )
    try:
        pending, oldest_age = await pending_outbox(session)
    except DBAPIError:
        # During a rolling migration, older schema instances may not yet have
        # the outbox table. Do not fail the general database health probe.
        await session.rollback()
        pending, oldest_age = 0, 0.0
    threshold = get_settings().audit_outbox_alert_seconds
    if oldest_age > threshold:
        log.warning(
            "audit_outbox_lag_threshold_exceeded",
            pending=pending,
            oldest_age_seconds=round(oldest_age, 3),
        )
    return ComponentHealth(
        status=ComponentStatus.OK,
        latency_ms=round((perf_counter() - started) * 1000, 2),
        detail=f"audit_outbox_pending={pending};oldest_age_seconds={round(oldest_age, 3)}",
    )


async def redis_health(client: Redis = Depends(get_redis)) -> ComponentHealth:
    """Ping Redis to verify cache/broker connectivity."""
    timeout = get_settings().health_check_timeout_seconds
    started = perf_counter()
    try:
        await asyncio.wait_for(client.ping(), timeout=timeout)
    except (RedisError, TimeoutError) as exc:
        log.warning("health.redis.failed", error=str(exc))
        return ComponentHealth(
            status=ComponentStatus.ERROR,
            latency_ms=round((perf_counter() - started) * 1000, 2),
            detail=str(exc),
        )
    return ComponentHealth(
        status=ComponentStatus.OK,
        latency_ms=round((perf_counter() - started) * 1000, 2),
    )


@router.get("/health", response_model=HealthResponse, summary="Check the API and its dependencies")
async def health(
    database: ComponentHealth = Depends(database_health),
    cache: ComponentHealth = Depends(redis_health),
) -> HealthResponse:
    """Return 200 when both dependencies are healthy, otherwise 503."""
    checks = {"database": database, "redis": cache}
    unhealthy = [name for name, result in checks.items() if result.status == ComponentStatus.ERROR]
    if unhealthy:
        raise AppError(
            ErrorCode.SERVICE_UNAVAILABLE,
            "One or more infrastructure dependencies are unavailable.",
            status_code=503,
            details={"unhealthy": unhealthy},
        )
    return HealthResponse(status=OverallStatus.OK, version=__version__, checks=checks)
