"""Encrypted document storage service."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from anyio import to_thread

from app.storage.base import FileStorage
from app.storage.envelope import (
    KeyRing,
    configured_active_key_version,
    decrypt_bytes,
    encrypt_bytes,
)


@dataclass(frozen=True)
class StoredFile:
    """Metadata returned after an encrypted file has been written."""

    storage_key: str
    key_version: str


class EncryptedFileStore:
    """Write/read/delete encrypted bytes through a swappable ``FileStorage``."""

    def __init__(
        self,
        backend: FileStorage,
        *,
        key_ring: KeyRing | None = None,
        active_key_version: str | None = None,
    ) -> None:
        self.backend = backend
        self.key_ring: KeyRing | None = dict(key_ring) if key_ring is not None else None
        self.active_key_version = active_key_version

    @staticmethod
    def new_storage_key(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
        """Build an opaque, unguessable key with no client-controlled data."""
        return f"{bank_id}/{case_id}/{uuid.uuid4()}"

    async def write(self, bank_id: uuid.UUID, case_id: uuid.UUID, plaintext: bytes) -> StoredFile:
        """Encrypt and persist bytes, returning the opaque key and key version."""
        version = self.active_key_version or configured_active_key_version()
        blob = encrypt_bytes(plaintext, version=version, key_ring=self.key_ring)
        storage_key = self.new_storage_key(bank_id, case_id)

        def persist() -> None:
            self.backend.put(storage_key, blob.data)

        await to_thread.run_sync(persist)
        return StoredFile(storage_key=storage_key, key_version=blob.key_version)

    async def read(self, storage_key: str, expected_key_version: str) -> bytes:
        """Load and decrypt a file, verifying its recorded key version."""

        def load() -> bytes:
            return self.backend.get(storage_key)

        raw = await to_thread.run_sync(load)
        return decrypt_bytes(
            raw, expected_version=expected_key_version, key_ring=self.key_ring
        ).data

    async def delete(self, storage_key: str) -> None:
        """Remove an encrypted file (idempotent)."""

        def remove() -> None:
            self.backend.delete(storage_key)

        await to_thread.run_sync(remove)

    async def exists(self, storage_key: str) -> bool:
        """Report whether the encrypted file is present."""

        def check() -> bool:
            return self.backend.exists(storage_key)

        return await to_thread.run_sync(check)

    @property
    def storage_key_ring(self) -> Mapping[str, bytes] | None:
        """Expose the injected ring for maintenance helpers and tests."""
        return self.key_ring
