"""Append-only, hash-chained audit log service."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from asyncio import AbstractEventLoop
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import AuditActorType
from app.core.errors import AppError, ErrorCode
from app.db.transaction import queue_after_commit
from app.modules.audit.models import (
    CHAIN_HEAD_ID,
    GENESIS_HASH,
    AuditChainHead,
    AuditLog,
    AuditOutbox,
)
from app.modules.audit.sanitizer import sanitize_metadata

# PostgreSQL serialises writers with a transaction-scoped advisory lock and a
# locked chain-head row. This per-event-loop mutex additionally serialises
# in-process callers (and keeps SQLite-based tests deterministic).
_append_locks: WeakKeyDictionary[AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


class ChainVerification(BaseModel):
    """Result of walking the whole audit chain in sequence order."""

    valid: bool
    entries_checked: int
    first_broken_sequence: int | None = None
    reason: str | None = None


def _append_lock() -> asyncio.Lock:
    """Return the append mutex bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    lock = _append_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _append_locks[loop] = lock
    return lock


@lru_cache(maxsize=1)
def _hmac_key() -> bytes:
    """Derive the dedicated audit HMAC key from settings."""
    return hashlib.sha256(get_settings().audit_hmac_key.encode("utf-8")).digest()


def _iso_utc(value: datetime) -> str:
    """Normalise timestamps (SQLite can return naive datetimes) to UTC ISO text."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def canonical_payload(
    *,
    sequence_number: int,
    actor_type: AuditActorType | str,
    actor_id: uuid.UUID | str | None,
    bank_id: uuid.UUID | str | None,
    action: str,
    target_type: str,
    target_id: str | None,
    metadata: dict[str, Any],
    ip: str | None,
    user_agent: str | None,
    created_at: datetime,
    prev_hash: str,
) -> bytes:
    """Canonical, stable byte representation of an audit entry + prev hash."""
    payload = {
        "sequence_number": sequence_number,
        "actor_type": getattr(actor_type, "value", actor_type),
        "actor_id": str(actor_id) if actor_id is not None else None,
        "bank_id": str(bank_id) if bank_id is not None else None,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "metadata": metadata,
        "ip": ip,
        "user_agent": user_agent,
        "created_at": _iso_utc(created_at),
        "prev_hash": prev_hash,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def compute_hash(
    *,
    sequence_number: int,
    actor_type: AuditActorType | str,
    actor_id: uuid.UUID | str | None,
    bank_id: uuid.UUID | str | None,
    action: str,
    target_type: str,
    target_id: str | None,
    metadata: dict[str, Any],
    ip: str | None,
    user_agent: str | None,
    created_at: datetime,
    prev_hash: str,
) -> str:
    """HMAC-SHA256 over the canonical entry (keyed, not a bare digest)."""
    return hmac.new(
        _hmac_key(),
        canonical_payload(
            sequence_number=sequence_number,
            actor_type=actor_type,
            actor_id=actor_id,
            bank_id=bank_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
            ip=ip,
            user_agent=user_agent,
            created_at=created_at,
            prev_hash=prev_hash,
        ),
        hashlib.sha256,
    ).hexdigest()


def hash_of_entry(entry: AuditLog) -> str:
    """Recompute the hash of a persisted row (used by verification and tests)."""
    return compute_hash(
        sequence_number=entry.sequence_number,
        actor_type=entry.actor_type,
        actor_id=entry.actor_id,
        bank_id=entry.bank_id,
        action=entry.action,
        target_type=entry.target_type,
        target_id=entry.target_id,
        metadata=entry.event_metadata,
        ip=entry.ip,
        user_agent=entry.user_agent,
        created_at=entry.created_at,
        prev_hash=entry.prev_hash,
    )


def _is_lock_timeout(exc: DBAPIError) -> bool:
    original = exc.orig
    return (
        getattr(original, "sqlstate", None) == "55P03"
        or getattr(original, "pgcode", None) == "55P03"
    )


def _lock_timeout_error() -> AppError:
    return AppError(
        ErrorCode.AUDIT_LOCK_TIMEOUT,
        "Audit append could not acquire its database lock in time.",
        status_code=503,
    )


async def _locked_chain_head(session: AsyncSession) -> AuditChainHead:
    """Lock the chain head first so the advisory section can stay short."""
    settings = get_settings()
    bind = session.get_bind()
    try:
        if bind.dialect.name == "postgresql":
            await session.execute(
                text("SELECT set_config('lock_timeout', :timeout, true)"),
                {"timeout": f"{settings.db_audit_lock_timeout_ms}ms"},
            )
        head = await session.scalar(
            select(AuditChainHead).where(AuditChainHead.id == CHAIN_HEAD_ID).with_for_update()
        )
        if head is None:
            head = AuditChainHead(id=CHAIN_HEAD_ID, sequence_number=0, last_hash=GENESIS_HASH)
            session.add(head)
            await session.flush()
        return head
    except DBAPIError as exc:
        if _is_lock_timeout(exc):
            raise _lock_timeout_error() from exc
        raise


async def _acquire_append_lock(session: AsyncSession) -> bool:
    """Acquire a session lock immediately before the audit insert."""
    if session.get_bind().dialect.name != "postgresql":
        return False
    try:
        await session.execute(
            text("SELECT pg_advisory_lock(:key)"),
            {"key": get_settings().audit_chain_lock_key},
        )
        return True
    except DBAPIError as exc:
        if _is_lock_timeout(exc):
            raise _lock_timeout_error() from exc
        raise


async def _release_append_lock(session: AsyncSession) -> None:
    """Release the session lock as soon as the audit row has flushed."""
    await session.execute(
        text("SELECT pg_advisory_unlock(:key)"),
        {"key": get_settings().audit_chain_lock_key},
    )


async def record(
    session: AsyncSession,
    *,
    action: str,
    target_type: str,
    actor_type: AuditActorType = AuditActorType.SYSTEM,
    actor_id: uuid.UUID | None = None,
    bank_id: uuid.UUID | None = None,
    target_id: uuid.UUID | str | None = None,
    metadata: dict[str, Any] | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
) -> AuditLog | AuditOutbox:
    """Append one sanitised entry to the chain (caller controls the commit)."""
    clean_metadata: dict[str, Any] = sanitize_metadata(metadata or {})
    created_at = datetime.now(UTC)
    if session.get_bind().dialect.name == "postgresql":
        queued = AuditOutbox(
            id=uuid.uuid4(),
            actor_type=getattr(actor_type, "value", actor_type),
            actor_id=actor_id,
            bank_id=bank_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            event_metadata=clean_metadata,
            ip=ip,
            user_agent=user_agent[:512] if user_agent else None,
            event_created_at=created_at,
        )
        session.add(queued)
        configured_database = make_url(get_settings().database_url).database
        bind = session.get_bind()
        bound_url = bind.url if isinstance(bind, Engine) else bind.engine.url
        if bound_url.database == configured_database:
            queue_after_commit(
                session,
                lambda: __import__(
                    "app.modules.audit.tasks", fromlist=["drain_audit_outbox"]
                ).drain_audit_outbox.delay(),
            )
        return queued

    async with _append_lock():
        head = await _locked_chain_head(session)
        sequence_number = head.sequence_number + 1
        prev_hash = head.last_hash
        str_target_id = str(target_id) if target_id is not None else None
        entry_hash = compute_hash(
            sequence_number=sequence_number,
            actor_type=actor_type,
            actor_id=actor_id,
            bank_id=bank_id,
            action=action,
            target_type=target_type,
            target_id=str_target_id,
            metadata=clean_metadata,
            ip=ip,
            user_agent=user_agent,
            created_at=created_at,
            prev_hash=prev_hash,
        )
        entry = AuditLog(
            id=uuid.uuid4(),
            sequence_number=sequence_number,
            actor_type=actor_type,
            actor_id=actor_id,
            bank_id=bank_id,
            action=action,
            target_type=target_type,
            target_id=str_target_id,
            event_metadata=clean_metadata,
            ip=ip,
            user_agent=user_agent,
            created_at=created_at,
            prev_hash=prev_hash,
            hash=entry_hash,
        )
        locked = await _acquire_append_lock(session)
        try:
            session.add(entry)
            head.sequence_number = sequence_number
            head.last_hash = entry_hash
            await session.flush()
        except DBAPIError:
            if locked and not session.is_active:
                await session.rollback()
                await _release_append_lock(session)
                locked = False
            raise
        finally:
            if locked and session.is_active:
                await _release_append_lock(session)
        return entry


async def pending_outbox(session: AsyncSession) -> tuple[int, float]:
    count, oldest = (
        await session.execute(
            select(func.count(AuditOutbox.outbox_seq), func.min(AuditOutbox.enqueued_at))
        )
    ).one()
    age = 0.0
    if oldest is not None:
        now = datetime.now(UTC)
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=UTC)
        age = max(0.0, (now - oldest).total_seconds())
    return int(count), age


async def drain_outbox(session_factory: Any, *, limit: int | None = None) -> int:
    """Chain pending audit events in outbox order using one short transaction."""
    settings = get_settings()
    batch_size = min(limit or settings.audit_chain_batch, settings.audit_chain_batch)
    async with session_factory() as session:
        if session.get_bind().dialect.name != "postgresql":
            async with session.begin():
                rows = list(
                    (
                        await session.scalars(
                            select(AuditOutbox).order_by(AuditOutbox.outbox_seq).limit(batch_size)
                        )
                    ).all()
                )
                for row in rows:
                    await _chain_one(session, row)
                    await session.delete(row)
                return len(rows)

        acquired = await session.scalar(
            text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
            {"lock_key": settings.audit_chain_lock_key},
        )
        if not acquired:
            await session.rollback()
            return 0
        try:
            await session.execute(text("SELECT set_config('app.audit_outbox_drain', 'on', true)"))
            rows = list(
                (
                    await session.scalars(
                        select(AuditOutbox)
                        .order_by(AuditOutbox.outbox_seq)
                        .limit(batch_size)
                        .with_for_update()
                    )
                ).all()
            )
            if not rows:
                await session.commit()
                return 0
            head = await _locked_chain_head(session)
            for row in rows:
                head.sequence_number += 1
                entry = AuditLog(
                    id=row.id,
                    sequence_number=head.sequence_number,
                    actor_type=AuditActorType(row.actor_type),
                    actor_id=row.actor_id,
                    bank_id=row.bank_id,
                    action=row.action,
                    target_type=row.target_type,
                    target_id=row.target_id,
                    event_metadata=row.event_metadata,
                    ip=row.ip,
                    user_agent=row.user_agent,
                    created_at=row.event_created_at,
                    prev_hash=head.last_hash,
                    hash="",
                )
                entry.hash = hash_of_entry_with_prev(entry, head.last_hash)
                head.last_hash = entry.hash
                session.add(entry)
                await session.delete(row)
            await session.flush()
            await session.commit()
            return len(rows)
        except Exception:
            await session.rollback()
            raise


async def _chain_one(session: AsyncSession, row: AuditOutbox) -> None:
    head = await _locked_chain_head(session)
    head.sequence_number += 1
    entry = AuditLog(
        id=row.id,
        sequence_number=head.sequence_number,
        actor_type=AuditActorType(row.actor_type),
        actor_id=row.actor_id,
        bank_id=row.bank_id,
        action=row.action,
        target_type=row.target_type,
        target_id=row.target_id,
        event_metadata=row.event_metadata,
        ip=row.ip,
        user_agent=row.user_agent,
        created_at=row.event_created_at,
        prev_hash=head.last_hash,
        hash="",
    )
    entry.hash = hash_of_entry_with_prev(entry, head.last_hash)
    head.last_hash = entry.hash
    session.add(entry)


def hash_of_entry_with_prev(entry: AuditLog, prev_hash: str) -> str:
    return compute_hash(
        sequence_number=entry.sequence_number,
        actor_type=entry.actor_type,
        actor_id=entry.actor_id,
        bank_id=entry.bank_id,
        action=entry.action,
        target_type=entry.target_type,
        target_id=entry.target_id,
        metadata=entry.event_metadata,
        ip=entry.ip,
        user_agent=entry.user_agent,
        created_at=entry.created_at,
        prev_hash=prev_hash,
    )


# Backwards-compatible name used by the auth modules.
record_audit = record


async def record_request(
    session: AsyncSession,
    request: Request,
    *,
    action: str,
    target_type: str,
    target_id: uuid.UUID | str | None = None,
    bank_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
    actor_type: AuditActorType = AuditActorType.SYSTEM,
    actor_id: uuid.UUID | None = None,
) -> AuditLog | AuditOutbox:
    """Endpoint helper: fill IP/user-agent from the HTTP request before recording."""
    user_agent = request.headers.get("user-agent")
    return await record(
        session,
        action=action,
        target_type=target_type,
        target_id=target_id,
        bank_id=bank_id,
        metadata=metadata,
        actor_type=actor_type,
        actor_id=actor_id,
        ip=request.client.host if request.client else None,
        user_agent=user_agent[:512] if user_agent else None,
    )


async def verify_chain(session: AsyncSession) -> ChainVerification:
    """Walk the chain and report the first broken sequence number, if any."""
    entries = (
        await session.scalars(select(AuditLog).order_by(AuditLog.sequence_number.asc()))
    ).all()
    expected_sequence = 1
    expected_prev = GENESIS_HASH
    for entry in entries:
        if entry.sequence_number != expected_sequence:
            return ChainVerification(
                valid=False,
                entries_checked=expected_sequence - 1,
                first_broken_sequence=entry.sequence_number,
                reason="sequence gap or duplicate",
            )
        if entry.prev_hash != expected_prev:
            return ChainVerification(
                valid=False,
                entries_checked=expected_sequence - 1,
                first_broken_sequence=entry.sequence_number,
                reason="prev_hash does not match the preceding entry",
            )
        if not hmac.compare_digest(hash_of_entry(entry), entry.hash):
            return ChainVerification(
                valid=False,
                entries_checked=entry.sequence_number,
                first_broken_sequence=entry.sequence_number,
                reason="entry hash mismatch (tampering detected)",
            )
        expected_prev = entry.hash
        expected_sequence += 1
    return ChainVerification(valid=True, entries_checked=len(entries))
