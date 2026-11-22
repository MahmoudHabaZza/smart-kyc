"""Reusable FastAPI dependencies.

Centralising infrastructure access here is also where tenant scoping and RBAC
will be enforced in later steps, instead of being repeated in every endpoint.
"""

from __future__ import annotations

from typing import cast

from fastapi import Request
from redis.asyncio import Redis


def get_redis(request: Request) -> Redis:
    """Return the Redis client created during application startup."""
    return cast("Redis", request.app.state.redis)
