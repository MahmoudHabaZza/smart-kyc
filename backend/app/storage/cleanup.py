"""Periodic cleanup of encrypted files that never acquired a DB row."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from anyio import to_thread
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction, AuditActorType
from app.db.tenancy import platform_scope
from app.modules.audit.service import record
from app.modules.cases.models import Document
from app.storage.base import FileStorage


def _bank_id_from_key(storage_key: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(storage_key.split("/", 1)[0])
    except (ValueError, AttributeError):
        return None


async def delete_orphaned_files(
    session: AsyncSession,
    backend: FileStorage,
    *,
    older_than_seconds: int,
    now: datetime | None = None,
) -> list[str]:
    """Delete files older than the threshold that have no ``documents`` row.

    This is platform maintenance: the full document-key list is read under
    ``platform_scope`` because orphan files have no row to obtain a tenant from.
    Each deletion is audited with opaque identifiers only.
    """
    reference = now or datetime.now(UTC)
    cutoff = reference - timedelta(seconds=older_than_seconds)
    with platform_scope():
        known_keys = set((await session.execute(select(Document.storage_key))).scalars().all())

    deleted: list[str] = []
    for storage_key, created_at in backend.iter_keys():
        if storage_key in known_keys or created_at >= cutoff:
            continue
        await to_thread.run_sync(backend.delete, storage_key)
        deleted.append(storage_key)
        await record(
            session,
            action=AuditAction.DOCUMENT_ORPHAN_DELETED,
            target_type="stored_file",
            target_id=hashlib.sha256(storage_key.encode("utf-8")).hexdigest(),
            bank_id=_bank_id_from_key(storage_key),
            actor_type=AuditActorType.SYSTEM,
            metadata={"reason_code": "NO_DOCUMENT_ROW"},
        )
    return deleted
