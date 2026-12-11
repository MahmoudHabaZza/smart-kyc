"""ID-front upload orchestration: validation, retries, storage and status."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from fastapi import Request, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import (
    AIStatus,
    AuditAction,
    AuditActorType,
    DecisionOutcome,
    DecisionSource,
    DocumentKind,
    DocumentStatus,
    RetryStage,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.db.tenancy import platform_scope, require_bank_id
from app.db.transaction import queue_after_commit
from app.modules.audit.models import AuditLog
from app.modules.audit.service import record_request
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.cases.service import attempts_for, record_stage_result, register_failure
from app.modules.cases.state_machine import transition_case
from app.modules.client.file_validation import FileValidationError, validate_image_upload
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import transition_session
from app.storage.service import EncryptedFileStore

log = get_logger(__name__)
_UPLOADABLE_STATUSES = frozenset(
    {CaseStatus.READY_FOR_ID_VERIFICATION, CaseStatus.RESUBMISSION_REQUIRED}
)


class UploadFailurePoint(StrEnum):
    """Test-only injection points used to prove all-or-nothing persistence."""

    AFTER_FILE_WRITE = "after_file_write"
    BEFORE_DB_COMMIT = "before_db_commit"
    BEFORE_STATUS_TRANSITION = "before_status_transition"


@dataclass(frozen=True)
class UploadOutcome:
    """Non-sensitive confirmation returned by the upload endpoint."""

    document_id: uuid.UUID
    case_id: uuid.UUID
    case_status: CaseStatus
    version: int
    checksum_sha256: str
    duplicate_document_hash: bool
    next_step: str


def dispatch_id_verification(
    bank_id: uuid.UUID, case_id: uuid.UUID, start_stage: str | None = None
) -> None:
    """Send IDs only to the dedicated AI queue after the upload commits."""
    # Imported lazily so API startup does not import the worker task registry.
    from app.workers.tasks import run_id_verification

    args = [str(bank_id), str(case_id)]
    if start_stage is not None:
        args.append(start_stage)
    run_id_verification.apply_async(args=args, queue="ai")


async def enqueue_id_verification(
    session: AsyncSession, case_id: uuid.UUID, *, start_stage: StageType | None = None
) -> VerificationCase:
    """Mark the case in progress and queue the pipeline after commit.

    Callers are unchanged from Step 5 unless they explicitly request a
    ``start_stage``. Loading under ``platform_scope`` makes the hook usable from
    any caller; the bank is always taken from the case row. If the surrounding
    transaction rolls back, the after-commit callback is discarded and no task
    is dispatched.
    """
    log.info(
        "hook.enqueue_id_verification",
        case_id=str(case_id),
        start_stage=start_stage.value if start_stage is not None else None,
    )
    with platform_scope():
        case = await session.get(VerificationCase, case_id)
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND, "Verification case not found.", status_code=404)
    transition_case(case, CaseStatus.ID_VERIFICATION_IN_PROGRESS)
    await session.flush()
    bank_id = case.bank_id
    if start_stage is None:
        queue_after_commit(session, lambda: dispatch_id_verification(bank_id, case_id))
    else:
        queued_stage = start_stage.value
        queue_after_commit(
            session, lambda: dispatch_id_verification(bank_id, case_id, queued_stage)
        )
    return case


async def _has_duplicate_hash(
    session: AsyncSession, *, case_id: uuid.UUID, checksum_sha256: str
) -> bool:
    """Flag reuse across different cases of the current bank only."""
    bank_id = require_bank_id()
    duplicate = (
        await session.execute(
            select(Document.id)
            .where(
                Document.bank_id == bank_id,
                Document.case_id != case_id,
                Document.checksum_sha256 == checksum_sha256,
                Document.status != DocumentStatus.DELETED,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return duplicate is not None


async def _active_document(session: AsyncSession, *, case_id: uuid.UUID) -> Document | None:
    return (
        await session.execute(
            select(Document).where(
                Document.case_id == case_id,
                Document.kind == DocumentKind.ID_FRONT,
                Document.status == DocumentStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()


def _inject_failure(point: UploadFailurePoint, wanted: UploadFailurePoint | None) -> None:
    if wanted is point:
        raise RuntimeError(f"Injected failure at {point.value}.")


async def _enforce_total_upload_limit(
    session: AsyncSession,
    *,
    case: VerificationCase,
    entity: VerificationSession,
    request: Request,
) -> None:
    """Count every attempt that reaches this service, then enforce the hard cap.

    Rate-limited requests never reach this function, so they are excluded by
    construction. Invalid images are counted before validation, and an over-cap
    attempt is itself counted before the request is refused.
    """
    settings = get_settings()
    case.id_upload_count += 1
    await session.flush()
    if case.id_upload_count <= settings.max_total_id_uploads:
        return

    code = ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value
    case.id_failure_codes = list(dict.fromkeys([*case.id_failure_codes, code]))
    await record_request(
        session,
        request,
        action=AuditAction.TOTAL_UPLOAD_LIMIT_EXCEEDED,
        target_type="verification_case",
        target_id=case.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={
            "reason_code": code,
            "upload_count": case.id_upload_count,
            "limit": settings.max_total_id_uploads,
        },
    )
    await session.commit()
    raise AppError(
        ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED,
        "The total ID upload limit for this case has been reached.",
        status_code=409,
        details={
            "upload_count": case.id_upload_count,
            "limit": settings.max_total_id_uploads,
        },
    )


async def _reject_invalid_upload(
    session: AsyncSession,
    *,
    case: VerificationCase,
    entity: VerificationSession,
    request: Request,
    error: FileValidationError,
) -> None:
    """Consume one retry and, on the third failure, reject the case/session."""
    settings = get_settings()
    reason = error.reason.value
    exhausted = await register_failure(session, case, RetryStage.FILE_UPLOAD)
    used = await attempts_for(session, case, RetryStage.FILE_UPLOAD)
    remaining = max(0, settings.max_stage_attempts - used)
    error.details = {**(error.details or {}), "attempts_remaining": remaining}

    if exhausted:
        transition_case(case, CaseStatus.REJECTED)
        transition_session(entity, SessionStatus.REJECTED)
        from app.modules.decisions.service import create_decision

        await create_decision(
            session,
            bank_id=entity.bank_id,
            outcome=DecisionOutcome.REJECTED,
            reason_codes=[ErrorCode.RETRY_LIMIT_EXCEEDED.value],
            breakdown={"file_upload_reason": reason, "attempts": used},
            case_id=case.id,
            source=DecisionSource.AUTOMATED,
        )
        await record_request(
            session,
            request,
            action=AuditAction.RETRY_LIMIT_EXCEEDED,
            target_type="verification_case",
            target_id=case.id,
            bank_id=entity.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={"reason_code": "RETRY_LIMIT_EXCEEDED", "attempts": used},
        )
    elif case.status is not CaseStatus.RESUBMISSION_REQUIRED:
        transition_case(case, CaseStatus.RESUBMISSION_REQUIRED)

    await record_request(
        session,
        request,
        action=AuditAction.ID_DOCUMENT_REJECTED_INVALID,
        target_type="verification_case",
        target_id=case.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={"reason_code": reason, "attempts_remaining": remaining},
    )

    await session.commit()


async def upload_id_document(
    session: AsyncSession,
    *,
    case: VerificationCase,
    entity: VerificationSession,
    upload: UploadFile,
    request: Request,
    store: EncryptedFileStore,
    failure_point: UploadFailurePoint | None = None,
) -> UploadOutcome:
    """Validate, encrypt and atomically persist one ID-front image."""
    if case.status not in _UPLOADABLE_STATUSES:
        raise AppError(
            ErrorCode.SESSION_NOT_READY,
            "The case is not ready for ID document upload.",
            status_code=409,
            details={"case_status": case.status.value},
        )

    await _enforce_total_upload_limit(session, case=case, entity=entity, request=request)

    try:
        validated = await validate_image_upload(upload)
    except FileValidationError as error:
        await _reject_invalid_upload(
            session, case=case, entity=entity, request=request, error=error
        )
        raise

    settings = get_settings()
    duplicate = await _has_duplicate_hash(
        session, case_id=case.id, checksum_sha256=validated.sha256
    )
    previous = await _active_document(session, case_id=case.id)
    version = previous.version + 1 if previous is not None else 1
    attempt_number = await attempts_for(session, case, RetryStage.FILE_UPLOAD) + 1
    stored: str | None = None

    try:
        written = await store.write(entity.bank_id, case.id, validated.content)
        stored = written.storage_key
        _inject_failure(UploadFailurePoint.AFTER_FILE_WRITE, failure_point)

        document = Document(
            bank_id=entity.bank_id,
            case_id=case.id,
            kind=DocumentKind.ID_FRONT,
            version=version,
            attempt_number=attempt_number,
            storage_key=written.storage_key,
            key_version=written.key_version,
            content_type=validated.content_type,
            width=validated.width,
            height=validated.height,
            size_bytes=len(validated.content),
            checksum_sha256=validated.sha256,
            status=DocumentStatus.ACTIVE,
            delete_after=datetime.now(UTC) + timedelta(days=settings.document_retention_days),
        )
        session.add(document)
        await session.flush()

        superseded_version = previous.version if previous is not None else None
        if previous is not None:
            previous.status = DocumentStatus.SUPERSEDED

        indicators = {**validated.indicators, "duplicate_document_hash": duplicate}
        await record_stage_result(
            session,
            case,
            StageType.FILE_UPLOAD,
            score=1.0,
            status=AIStatus.PASS,
            indicators=indicators,
        )
        _inject_failure(UploadFailurePoint.BEFORE_STATUS_TRANSITION, failure_point)
        case = await enqueue_id_verification(session, case.id)
        _inject_failure(UploadFailurePoint.BEFORE_DB_COMMIT, failure_point)
        if previous is not None:
            await record_request(
                session,
                request,
                action=AuditAction.ID_DOCUMENT_SUPERSEDED,
                target_type="document",
                target_id=previous.id,
                bank_id=entity.bank_id,
                actor_type=AuditActorType.SYSTEM,
                metadata={"version": superseded_version},
            )
        await record_request(
            session,
            request,
            action=AuditAction.ID_DOCUMENT_UPLOADED,
            target_type="document",
            target_id=document.id,
            bank_id=entity.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={
                "version": version,
                "document_kind": DocumentKind.ID_FRONT.value,
                "duplicate_document_hash": duplicate,
            },
        )
        await session.commit()
    except Exception:
        await session.rollback()
        if stored is not None:
            await store.delete(stored)
        raise

    return UploadOutcome(
        document_id=document.id,
        case_id=case.id,
        case_status=case.status,
        version=version,
        checksum_sha256=validated.sha256,
        duplicate_document_hash=duplicate,
        next_step="id_verification_in_progress",
    )


async def recent_upload_error_codes(
    session: AsyncSession, *, target_id: uuid.UUID, limit: int = 5
) -> list[str]:
    """Return the latest stable reason codes only (never filenames or PII)."""
    actions = [
        AuditAction.ID_DOCUMENT_REJECTED_INVALID,
        AuditAction.SELFIE_DOCUMENT_REJECTED_INVALID,
        AuditAction.RETRY_LIMIT_EXCEEDED,
        AuditAction.TOTAL_UPLOAD_LIMIT_EXCEEDED,
        AuditAction.BIOMETRIC_TOTAL_UPLOAD_LIMIT_EXCEEDED,
    ]
    with platform_scope():
        rows = (
            (
                await session.execute(
                    select(AuditLog.event_metadata)
                    .where(AuditLog.target_id == str(target_id), AuditLog.action.in_(actions))
                    .order_by(AuditLog.sequence_number.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
    codes: list[str] = []
    for metadata in rows:
        code = metadata.get("reason_code") if isinstance(metadata, dict) else None
        if isinstance(code, str) and code not in codes:
            codes.append(code)
    return codes
