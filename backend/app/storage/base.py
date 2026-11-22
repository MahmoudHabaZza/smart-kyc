"""Backend-agnostic byte storage interface.

The HTTP layer never sees a storage path or a public URL. Implementations may
be local disk, S3-compatible object storage, etc.; only this interface is part
of the application contract.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from datetime import datetime


class FileStorage(ABC):
    """Opaque key -> bytes storage, swappable without changing callers."""

    @abstractmethod
    def put(self, key: str, data: bytes) -> None:
        """Store ``data`` under an opaque ``key``."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Return the bytes stored under ``key``."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove ``key``; implementations should be idempotent."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Report whether ``key`` is currently stored."""

    def iter_keys(self) -> Iterator[tuple[str, datetime]]:
        """Yield ``(key, created_at)`` where supported (maintenance only).

        This is not required by the core interface: remote backends may list
        objects cheaply, but callers must tolerate the default empty iterator.
        """
        return iter(())
