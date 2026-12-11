"""Biometric start and encrypted selfie upload orchestration.

Only one selfie is captured per case: it serves both liveness and face match.
Every new selfie supersedes the previous encrypted version and restarts the
whole biometric pipeline. No image bytes, storage keys or similarity scores
are written to progress columns, audit metadata or logs.
"""

from __future__ import annotations

import asyncio
import uuid
from asyncio import AbstractEventLoop
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from weakref import WeakKeyDictionary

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
from app.db.tenancy import platform_scope, require_bank_id, tenant_scope
from app.db.transaction import queue_after_commit
from app.modules.audit.service import record, record_request
from app.modules.cases.models import CaseStatus, Document, ResubmissionGroup, VerificationCase
from app.modules.cases.service import attempts_for, record_stage_result, register_failure
from app.modules.cases.state_machine import transition_case
from app.modules.client.file_validation import FileValidationError, validate_selfie_upload
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import transition_session
from app.storage.service import EncryptedFileStore

log = get_logger(__name__)

# Stable codes the frontend maps to localised capture guidance. They never
# contain applicant data and are returned in a fixed order.
CAPTURE_INSTRUCTION_CODES: tuple[str, ...] = (
    "CAPTURE_ONE_CLEAR_FACE_SELFIE",
    "LOOK_STRAIGHT_AT_CAMERA",
    "ENSURE_EVEN_LIGHTING",
    "REMOVE_FACE_COVERINGS",
)

_ATTEMPT_STAGES: tuple[RetryStage, ...] = (
    RetryStage.SELFIE_UPLOAD,
    RetryStage.SELFIE_QUALITY,
    RetryStage.LIVENESS_FACE_MATCH,
)

_START_ALLOWED_STATUSES = frozenset(
    {
        CaseStatus.ID_VERIFICATION_PASSED,
        CaseStatus.BIOMETRIC_AWAITING_SELFIE,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
    }
)

_UPLOAD_ALLOWED_STATUSES = frozenset(
    {
        CaseStatus.ID_VERIFICATION_PASSED,
        CaseStatus.BIOMETRIC_AWAITING_SELFIE,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        CaseStatus.RESUBMISSION_REQUIRED,
    }
)


@dataclass(frozen=True)
class BiometricStartOutcome:
    """Non-sensitive confirmation for the biometric capture screen."""

    case_id: uuid.UUID
    case_status: CaseStatus
    capture_instructions: tuple[str, ...]
    attempts_remaining: dict[str, int]
    idempotent: bool


@dataclass(frozen=True)
class SelfieUploadOutcome:
    """Non-sensitive confirmation for one encrypted selfie version."""

    document_id: uuid.UUID
    case_id: uuid.UUID
    case_status: CaseStatus
    version: int
    checksum_sha256: str
    duplicate_selfie_hash: bool
    selfie_equals_id_image: bool
    next_step: str


def dispatch_biometric_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> None:
    """Send IDs only to the dedicated AI queue after the upload commits."""
    # Imported lazily so API startup does not import the worker task registry.
    from app.workers.tasks import run_biometric_verification

    run_biometric_verification.apply_async(args=[str(bank_id), str(case_id)], queue="ai")


async def biometric_attempts_remaining(
    session: AsyncSession, case: VerificationCase
) -> dict[str, int]:
    limit = get_settings().max_stage_attempts
    used = {stage: await attempts_for(session, case, stage) for stage in _ATTEMPT_STAGES}
    return {stage.value: max(0, limit - count) for stage, count in used.items()}


async def _active_document(
    session: AsyncSession, *, case_id: uuid.UUID, kind: DocumentKind
) -> Document | None:
    return (
        await session.execute(
            select(Document).where(
                Document.case_id == case_id,
                Document.kind == kind,
                Document.status == DocumentStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()


async def _case_for_session(
    session: AsyncSession, entity: VerificationSession
) -> VerificationCase | None:
    return (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()


def _assert_eligible(case: VerificationCase) -> None:
    """Fail closed when a case is not ready for biometric capture."""
    if case.status in {
        CaseStatus.CREATED,
        CaseStatus.READY_FOR_ID_VERIFICATION,
        CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        CaseStatus.REJECTED,
        CaseStatus.PENDING_MANUAL_REVIEW,
        CaseStatus.VERIFIED,
        CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
    }:
        raise AppError(
            ErrorCode.ID_VERIFICATION_REQUIRED
            if case.status
            in {
                CaseStatus.CREATED,
                CaseStatus.READY_FOR_ID_VERIFICATION,
                CaseStatus.ID_VERIFICATION_IN_PROGRESS,
            }
            else ErrorCode.BIOMETRIC_NOT_ALLOWED,
            "This case is not eligible to start biometric verification.",
            status_code=409,
            details={"case_status": case.status.value},
        )
    if case.status is CaseStatus.RESUBMISSION_REQUIRED and case.resubmission_group not in {
        None,
        ResubmissionGroup.BIOMETRIC.value,
    }:
        raise AppError(
            ErrorCode.ID_VERIFICATION_REQUIRED,
            "Personal information must be corrected before biometrics.",
            status_code=409,
            details={"case_status": case.status.value},
        )
    if (
        case.status not in _START_ALLOWED_STATUSES
        and case.status is not CaseStatus.RESUBMISSION_REQUIRED
    ):
        raise AppError(
            ErrorCode.BIOMETRIC_NOT_ALLOWED,
            "This case is not eligible to start biometric verification.",
            status_code=409,
            details={"case_status": case.status.value},
        )


async def start_biometric_verification(
    session: AsyncSession,
    *,
    entity: VerificationSession,
    request: Request,
) -> BiometricStartOutcome:
    """Enter biometric capture, idempotently, only after ID verification passed."""
    if entity.status is not SessionStatus.LINKED_TO_CASE:
        raise AppError(
            ErrorCode.BIOMETRIC_NOT_ALLOWED,
            "The session is not linked to a verification case.",
            status_code=409,
            details={"session_status": entity.status.value},
        )
    case = await _case_for_session(session, entity)
    if case is None:
        raise AppError(
            ErrorCode.BIOMETRIC_NOT_ALLOWED,
            "The session has no verification case.",
            status_code=409,
        )
    _assert_eligible(case)
    portrait = await _active_document(session, case_id=case.id, kind=DocumentKind.ID_PORTRAIT)
    if portrait is None:
        raise AppError(
            ErrorCode.ID_VERIFICATION_REQUIRED,
            "ID verification must produce an active portrait before biometrics.",
            status_code=409,
        )

    idempotent = case.status in {
        CaseStatus.BIOMETRIC_AWAITING_SELFIE,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        CaseStatus.RESUBMISSION_REQUIRED,
    }
    if not idempotent:
        transition_case(case, CaseStatus.BIOMETRIC_AWAITING_SELFIE)
        await record_request(
            session,
            request,
            action=AuditAction.BIOMETRIC_STARTED,
            target_type="verification_case",
            target_id=case.id,
            bank_id=entity.bank_id,
            actor_type=AuditActorType.SYSTEM,
            metadata={"case_status": case.status.value},
        )
        await session.commit()
    log.info(
        "biometric.start",
        case_id=str(case.id),
        case_status=case.status.value,
        idempotent=idempotent,
    )
    return BiometricStartOutcome(
        case_id=case.id,
        case_status=case.status,
        capture_instructions=CAPTURE_INSTRUCTION_CODES,
        attempts_remaining=await biometric_attempts_remaining(session, case),
        idempotent=idempotent,
    )


async def enqueue_biometric_verification(
    session: AsyncSession, case_id: uuid.UUID, *, reviewer_override: bool = False
) -> VerificationCase:
    """Mark a case in progress and queue the pipeline only after commit."""
    log.info("hook.enqueue_biometric_verification", case_id=str(case_id))
    with platform_scope():
        case = await session.get(VerificationCase, case_id)
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND, "Verification case not found.", status_code=404)
    bank_id = case.bank_id
    with tenant_scope(bank_id):
        if case.status is not CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS:
            transition_case(
                case,
                CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
                reviewer_override=reviewer_override,
            )
        case.biometric_current_stage = StageType.SELFIE_QUALITY.value
        await session.flush()
    queue_after_commit(session, lambda: dispatch_biometric_verification(bank_id, case_id))
    return case


async def reviewer_resubmit_biometrics(session: AsyncSession, case_id: uuid.UUID) -> CaseStatus:
    """Resume a biometric manual review without consuming any retry counters.

    A reviewer may re-run the already captured selfie. This hook deliberately
    does not touch ``CaseStageAttempt`` rows or ``selfie_upload_count``; the
    caller commits the queued pipeline dispatch in the same transaction.
    """
    with platform_scope():
        case = await session.get(VerificationCase, case_id)
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND, "Verification case not found.", status_code=404)
    if case.status is not CaseStatus.PENDING_MANUAL_REVIEW:
        raise AppError(
            ErrorCode.BIOMETRIC_NOT_ALLOWED,
            "Only a biometric manual review can be resumed by a reviewer.",
            status_code=409,
            details={"case_status": case.status.value},
        )
    case.biometric_failure_codes = []
    bank_id = case.bank_id
    resumed = await enqueue_biometric_verification(session, case_id, reviewer_override=True)
    await record(
        session,
        action=AuditAction.REVIEWER_RESUBMISSION_NO_RETRY.value,
        target_type="verification_case",
        target_id=case_id,
        bank_id=bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={"status": resumed.status.value, "stage": StageType.SELFIE_QUALITY.value},
    )
    return resumed.status


async def _enforce_total_upload_limit(
    session: AsyncSession,
    *,
    case: VerificationCase,
    entity: VerificationSession,
    request: Request,
) -> None:
    """Count every attempt reaching this service, including invalid images."""
    settings = get_settings()
    case.selfie_upload_count += 1
    await session.flush()
    if case.selfie_upload_count <= settings.max_total_selfie_uploads:
        return

    code = ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value
    case.biometric_failure_codes = list(dict.fromkeys([*case.biometric_failure_codes, code]))
    await record_request(
        session,
        request,
        action=AuditAction.BIOMETRIC_TOTAL_UPLOAD_LIMIT_EXCEEDED,
        target_type="verification_case",
        target_id=case.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={
            "reason_code": code,
            "stage": RetryStage.SELFIE_UPLOAD.value,
            "upload_count": case.selfie_upload_count,
            "limit": settings.max_total_selfie_uploads,
        },
    )
    await session.commit()
    raise AppError(
        ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED,
        "The total selfie upload limit for this case has been reached.",
        status_code=409,
        details={
            "upload_count": case.selfie_upload_count,
            "limit": settings.max_total_selfie_uploads,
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
    """Consume one selfie-upload attempt; the third failure rejects the case."""
    settings = get_settings()
    reason = error.reason.value
    exhausted = await register_failure(session, case, RetryStage.SELFIE_UPLOAD)
    used = await attempts_for(session, case, RetryStage.SELFIE_UPLOAD)
    remaining = max(0, settings.max_stage_attempts - used)
    error.details = {**(error.details or {}), "attempts_remaining": remaining}
    case.biometric_current_stage = StageType.SELFIE_UPLOAD.value
    case.biometric_failure_codes = list(dict.fromkeys([*case.biometric_failure_codes, reason]))

    if exhausted:
        transition_case(case, CaseStatus.REJECTED)
        transition_session(entity, SessionStatus.REJECTED)
        from app.modules.decisions.service import create_decision

        await create_decision(
            session,
            bank_id=entity.bank_id,
            outcome=DecisionOutcome.REJECTED,
            reason_codes=[ErrorCode.RETRY_LIMIT_EXCEEDED.value],
            breakdown={"selfie_upload_reason": reason, "attempts": used},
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
            metadata={
                "reason_code": ErrorCode.RETRY_LIMIT_EXCEEDED.value,
                "stage": RetryStage.SELFIE_UPLOAD.value,
                "attempts": used,
            },
        )
    elif case.status is not CaseStatus.RESUBMISSION_REQUIRED:
        transition_case(
            case,
            CaseStatus.RESUBMISSION_REQUIRED,
            resubmission_group=ResubmissionGroup.BIOMETRIC,
        )
    await record_request(
        session,
        request,
        action=AuditAction.SELFIE_DOCUMENT_REJECTED_INVALID,
        target_type="verification_case",
        target_id=case.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={
            "reason_code": reason,
            "stage": RetryStage.SELFIE_UPLOAD.value,
            "attempts_remaining": remaining,
        },
    )
    await session.commit()


async def _has_duplicate_selfie_hash(
    session: AsyncSession, *, bank_id: uuid.UUID, case_id: uuid.UUID, checksum: str
) -> bool:
    """Flag selfie-hash reuse in other cases of the same bank only."""
    duplicate = (
        await session.execute(
            select(Document.id)
            .where(
                Document.bank_id == bank_id,
                Document.case_id != case_id,
                Document.kind == DocumentKind.SELFIE,
                Document.checksum_sha256 == checksum,
                Document.status != DocumentStatus.DELETED,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return duplicate is not None


async def _selfie_equals_id_image(
    session: AsyncSession, *, case_id: uuid.UUID, checksum: str
) -> bool:
    """Flag an exact normalised-byte match with the active ID image/portrait."""
    checksums = (
        (
            await session.execute(
                select(Document.checksum_sha256).where(
                    Document.case_id == case_id,
                    Document.kind.in_((DocumentKind.ID_FRONT, DocumentKind.ID_PORTRAIT)),
                    Document.status == DocumentStatus.ACTIVE,
                )
            )
        )
        .scalars()
        .all()
    )
    return checksum in set(checksums)


_selfie_upload_locks: WeakKeyDictionary[
    AbstractEventLoop, dict[tuple[uuid.UUID, uuid.UUID], asyncio.Lock]
] = WeakKeyDictionary()


def _selfie_upload_lock(bank_id: uuid.UUID, case_id: uuid.UUID) -> asyncio.Lock:
    """Serialise concurrent uploads for one case within this API process.

    The partial unique index on active selfies is the cross-worker guarantee;
    this loop-scoped lock keeps a stale case read from racing a newer version.
    """
    loop = asyncio.get_running_loop()
    locks = _selfie_upload_locks.get(loop)
    if locks is None:
        locks = {}
        _selfie_upload_locks[loop] = locks
    key = (bank_id, case_id)
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


async def upload_selfie(
    session: AsyncSession,
    *,
    case: VerificationCase,
    entity: VerificationSession,
    upload: UploadFile,
    request: Request,
    store: EncryptedFileStore,
) -> SelfieUploadOutcome:
    """Validate, encrypt and atomically persist exactly one selfie version."""
    async with _selfie_upload_lock(case.bank_id, case.id):
        # The router loads the case before acquiring the lock; refresh so a
        # competing upload's committed version is never overwritten.
        await session.refresh(case)
        if case.status not in _UPLOAD_ALLOWED_STATUSES or (
            case.status is CaseStatus.RESUBMISSION_REQUIRED
            and case.resubmission_group not in {None, ResubmissionGroup.BIOMETRIC.value}
        ):
            raise AppError(
                ErrorCode.BIOMETRIC_NOT_ALLOWED,
                "This case is not ready for selfie upload.",
                status_code=409,
                details={"case_status": case.status.value},
            )
        portrait = await _active_document(session, case_id=case.id, kind=DocumentKind.ID_PORTRAIT)
        if portrait is None:
            raise AppError(
                ErrorCode.ID_VERIFICATION_REQUIRED,
                "ID verification must produce an active portrait before biometrics.",
                status_code=409,
            )

        bank_id = require_bank_id()
        await _enforce_total_upload_limit(session, case=case, entity=entity, request=request)

        try:
            validated = await validate_selfie_upload(upload)
        except FileValidationError as error:
            await _reject_invalid_upload(
                session, case=case, entity=entity, request=request, error=error
            )
            raise

        settings = get_settings()
        duplicate = await _has_duplicate_selfie_hash(
            session, bank_id=bank_id, case_id=case.id, checksum=validated.sha256
        )
        equals_id = await _selfie_equals_id_image(
            session, case_id=case.id, checksum=validated.sha256
        )
        previous = await _active_document(session, case_id=case.id, kind=DocumentKind.SELFIE)
        version = previous.version + 1 if previous is not None else 1
        attempt_number = await attempts_for(session, case, RetryStage.SELFIE_UPLOAD) + 1
        stored: str | None = None

        try:
            written = await store.write(bank_id, case.id, validated.content)
            stored = written.storage_key
            if previous is not None:
                # Release the partial unique index before inserting the next
                # active selfie, so only one version is ever active.
                previous.status = DocumentStatus.SUPERSEDED
                await session.flush()

            document = Document(
                bank_id=bank_id,
                case_id=case.id,
                kind=DocumentKind.SELFIE,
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
                delete_after=datetime.now(UTC) + timedelta(days=settings.selfie_retention_days),
            )
            session.add(document)
            await session.flush()

            indicators = {
                **validated.indicators,
                "duplicate_selfie_hash": duplicate,
                "selfie_equals_id_image": equals_id,
            }
            await record_stage_result(
                session,
                case,
                StageType.SELFIE_UPLOAD,
                score=1.0,
                status=AIStatus.PASS,
                indicators=indicators,
            )
            # A new selfie always restarts the full biometric pipeline.
            case.biometric_failure_codes = []
            case = await enqueue_biometric_verification(session, case.id)
            if previous is not None:
                await record_request(
                    session,
                    request,
                    action=AuditAction.SELFIE_DOCUMENT_SUPERSEDED,
                    target_type="document",
                    target_id=previous.id,
                    bank_id=bank_id,
                    actor_type=AuditActorType.SYSTEM,
                    metadata={"version": previous.version},
                )
            await record_request(
                session,
                request,
                action=AuditAction.SELFIE_DOCUMENT_UPLOADED,
                target_type="document",
                target_id=document.id,
                bank_id=bank_id,
                actor_type=AuditActorType.SYSTEM,
                metadata={
                    "version": version,
                    "document_kind": DocumentKind.SELFIE.value,
                    "duplicate_selfie_hash": duplicate,
                    "selfie_equals_id_image": equals_id,
                },
            )
            await session.commit()
        except Exception:
            await session.rollback()
            if stored is not None:
                await store.delete(stored)
            raise

        return SelfieUploadOutcome(
            document_id=document.id,
            case_id=case.id,
            case_status=case.status,
            version=version,
            checksum_sha256=validated.sha256,
            duplicate_selfie_hash=duplicate,
            selfie_equals_id_image=equals_id,
            next_step="biometric_verification_in_progress",
        )
