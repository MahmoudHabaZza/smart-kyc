"""Small fixed-window Redis rate limiter shared by Step 4 endpoints."""

from __future__ import annotations

from redis.asyncio import Redis


class FixedWindowLimiter:
    """Allow at most ``max_hits`` increments of a key per window.

    Keys must be opaque identifiers or hashes — never raw PII or secrets.
    """

    def __init__(
        self,
        redis: Redis,
        *,
        namespace: str,
        max_hits: int,
        window_seconds: int,
    ) -> None:
        self.redis = redis
        self.namespace = namespace
        self.max_hits = max_hits
        self.window_seconds = window_seconds

    def key(self, identifier: str) -> str:
        """Build a namespaced Redis key."""
        return f"rate:{self.namespace}:{identifier}"

    async def allow(self, identifier: str) -> bool:
        """Record one hit and report whether it is within the limit."""
        key = self.key(identifier)
        hits = int(await self.redis.incr(key))
        if hits == 1:
            await self.redis.expire(key, self.window_seconds)
        return hits <= self.max_hits
