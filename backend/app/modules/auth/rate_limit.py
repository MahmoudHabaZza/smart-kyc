"""Redis-backed login throttling, per IP and per email."""

from __future__ import annotations

import hashlib

from redis.asyncio import Redis


class LoginRateLimiter:
    """Temporary lockout after repeated login failures.

    Email addresses are hashed before being used as Redis keys, so the rate
    limiter does not create a second searchable copy of PII.
    """

    def __init__(
        self,
        redis: Redis,
        *,
        max_failures: int,
        failure_window_seconds: int,
        lockout_seconds: int,
    ) -> None:
        self.redis = redis
        self.max_failures = max_failures
        self.failure_window_seconds = failure_window_seconds
        self.lockout_seconds = lockout_seconds

    @staticmethod
    def email_fingerprint(email: str) -> str:
        return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()

    @staticmethod
    def _ip_key(ip: str) -> str:
        return f"auth:fail:ip:{ip}"

    def _email_key(self, email: str) -> str:
        return f"auth:fail:email:{self.email_fingerprint(email)}"

    @staticmethod
    def _ip_lock_key(ip: str) -> str:
        return f"auth:lock:ip:{ip}"

    def _email_lock_key(self, email: str) -> str:
        return f"auth:lock:email:{self.email_fingerprint(email)}"

    async def _increment(self, key: str) -> int:
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, self.failure_window_seconds)
        return int(count)

    async def is_locked(self, ip: str, email: str) -> bool:
        """Whether either the IP or the email is currently locked out."""
        ip_lock = await self.redis.get(self._ip_lock_key(ip))
        email_lock = await self.redis.get(self._email_lock_key(email))
        return ip_lock is not None or email_lock is not None

    async def record_failure(self, ip: str, email: str) -> bool:
        """Record a failure; return ``True`` when this failure causes lockout."""
        ip_count = await self._increment(self._ip_key(ip))
        email_count = await self._increment(self._email_key(email))
        if max(ip_count, email_count) < self.max_failures:
            return False
        await self.redis.set(self._ip_lock_key(ip), "1", ex=self.lockout_seconds)
        await self.redis.set(self._email_lock_key(email), "1", ex=self.lockout_seconds)
        return True

    async def clear(self, ip: str, email: str) -> None:
        """Clear failure counters after a successful login."""
        await self.redis.delete(
            self._ip_key(ip),
            self._email_key(email),
            self._ip_lock_key(ip),
            self._email_lock_key(email),
        )
