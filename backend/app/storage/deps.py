"""FastAPI dependency for the encrypted document store."""

from __future__ import annotations

from functools import lru_cache

from app.core.config import get_settings
from app.storage.local import LocalFileSystemStorage
from app.storage.service import EncryptedFileStore


@lru_cache(maxsize=1)
def get_document_store() -> EncryptedFileStore:
    """Return the process-wide store (overridable in tests)."""
    settings = get_settings()
    return EncryptedFileStore(LocalFileSystemStorage(settings.storage_root))
