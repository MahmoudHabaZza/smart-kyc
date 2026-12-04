"""Bank session initiation and client-facing verification endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_redis
from app.core.disclosure import AUTOMATED_CLIENT_STAGE
from app.core.enums import AuditAction, AuditActorType, DocumentKind, DocumentStatus, RetryStage
from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import FixedWindowLimiter
from app.core.time import as_utc
from app.db.session import get_db_session
from app.db.tenancy import platform_scope
from app.modules.audit.service import record, record_request
from app.modules.banks.deps import BankAppContext, get_bank_app_context
from app.modules.banks.models import Bank
from app.modules.cases.models import (
    CaseStageAttempt,
    CaseStatus,
    Document,
    ResubmissionGroup,
    VerificationCase,
)
from app.modules.client.biometric_upload import (
    biometric_attempts_remaining,
    start_biometric_verification,
    upload_selfie,
)
from app.modules.client.deps import ClientContext, get_client_session_context
from app.modules.client.document_upload import (
    recent_upload_error_codes,
    upload_id_document,
)
from app.modules.client.security import create_client_token
from app.modules.client.service import (
    correct_personal_info,
    create_bank_session,
    current_step,
    record_consent,
    submit_personal_info,
)
from app.modules.consent.notices import ConsentNotice, get_notice
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.service import (
    consume_session_token,
    find_session_by_token_hash,
    hash_session_token,
)
from app.storage.deps import get_document_store
from app.storage.service import EncryptedFileStore

bank_router = APIRouter(prefix="/bank", tags=["bank"])
client_router = APIRouter(prefix="/client", tags=["client"])

RequiredAction = Literal[
    "UPLOAD_NEW_ID_IMAGE",
    "CORRECT_PERSONAL_DATA",
    "CAPTURE_NEW_SELFIE",
    "START_BIOMETRIC",
    "WAIT",
    "NONE",
]
RedirectOutcome = Literal["verified", "rejected", "pending_review", "cancelled"]


class CreateSessionRequest(BaseModel):
    """Bank's own application reference plus its pre-registered return URL."""

    client_reference: str = Field(min_length=1, max_length=255)
    return_url: str = Field(min_length=1, max_length=2048)
    language: Literal["ar", "en"] | None = None


class CreateSessionResponse(BaseModel):
    """Session identifiers and the single-use launch token."""

    session_id: uuid.UUID
    launch_token: str
    launch_url: str
    expires_at: datetime
    status: SessionStatus
    reused: bool


class RedeemRequest(BaseModel):
    """The launch token embedded in the bank redirect."""

    launch_token: str = Field(min_length=1, max_length=512)


class RedeemResponse(BaseModel):
    """Short-lived client JWT bound to the redeemed session."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    session_id: uuid.UUID


class RedirectInfo(BaseModel):
    """Untrusted return hint; the bank trusts only signed webhook/pull decisions."""

    redirect_url: str


class SessionStatusResponse(BaseModel):
    """Progress payload polled by the client frontend."""

    session_id: uuid.UUID
    session_status: SessionStatus
    case_status: str | None
    current_step: str
    retry_counters_remaining: dict[str, int]
    id_document_uploaded: bool = False
    id_document_version: int | None = None
    last_error_codes: list[str] = Field(default_factory=list)
    id_current_stage: str | None = None
    id_failure_codes: list[str] = Field(default_factory=list)
    id_mismatched_fields: list[str] = Field(default_factory=list)
    biometric_current_stage: str | None = None
    biometric_failure_codes: list[str] = Field(default_factory=list)
    biometric_attempts_remaining: dict[str, int] = Field(default_factory=dict)
    # All automated checks share one generic stage label. Internal stage names,
    # gate statuses, reason codes, list/match types and PII stay server-side.
    automated_current_stage: str | None = None
    verification_outcome: Literal["NONE", "VERIFIED", "VERIFICATION_REJECTED", "PENDING_REVIEW"] = (
        "NONE"
    )
    total_selfie_uploads: int = 0
    required_action: RequiredAction = "NONE"
    total_uploads_remaining: int = 0
    expires_at: datetime
    return_url: str | None
    redirect: RedirectInfo | None = None


class ConsentResponse(BaseModel):
    """Consent decision outcome, including the bank return URL on decline."""

    session_id: uuid.UUID
    decision: str
    session_status: SessionStatus
    idempotent: bool
    return_url: str | None


class ConsentRequest(BaseModel):
    """Applicant consent decision for a specific notice version."""

    decision: Literal["accepted", "declined"]
    notice_version: str = Field(min_length=1, max_length=20)


class PersonalInfoRequest(BaseModel):
    """Raw applicant input; field-level validation returns stable codes."""

    full_name: str = Field(min_length=1, max_length=200)
    date_of_birth: str = Field(min_length=1, max_length=32)
    address: str = Field(min_length=1, max_length=500)
    national_id: str = Field(min_length=1, max_length=64)
    gender: str = Field(min_length=1, max_length=16)


class PersonalInfoResponse(BaseModel):
    """Onboarding confirmation; the national ID is always masked."""

    session_id: uuid.UUID
    case_id: uuid.UUID
    case_status: str
    national_id_masked: str
    next_step: str
    message: str = "Personal information recorded."


class PersonalInfoCorrectionResponse(BaseModel):
    """Correction confirmation; only stable field names are returned."""

    session_id: uuid.UUID
    case_id: uuid.UUID
    case_status: str
    national_id_masked: str
    next_step: str
    changed_fields: list[str]
    message: str = "Personal information corrected and verification restarted."


class IdDocumentUploadResponse(BaseModel):
    """Confirmation for one encrypted, normalised ID-front image."""

    document_id: uuid.UUID
    case_id: uuid.UUID
    case_status: str
    version: int
    checksum_sha256: str
    duplicate_document_hash: bool
    next_step: str


class BiometricStartResponse(BaseModel):
    """Idempotent capture instructions and remaining attempts."""

    case_id: uuid.UUID
    case_status: str
    capture_instructions: list[str]
    attempts_remaining: dict[str, int]
    idempotent: bool


class SelfieUploadResponse(BaseModel):
    """Confirmation for one encrypted selfie version (no scores or keys)."""

    document_id: uuid.UUID
    case_id: uuid.UUID
    case_status: str
    version: int
    checksum_sha256: str
    duplicate_selfie_hash: bool
    selfie_equals_id_image: bool
    next_step: str


def get_redeem_limiter(redis: Redis = Depends(get_redis)) -> FixedWindowLimiter:
    """Per-IP limiter for the public redemption endpoint."""
    settings = get_settings()
    return FixedWindowLimiter(
        redis,
        namespace="launch-redeem",
        max_hits=settings.launch_redeem_max_failures,
        window_seconds=settings.launch_redeem_window_seconds,
    )


def get_personal_info_limiter(redis: Redis = Depends(get_redis)) -> FixedWindowLimiter:
    """Per-session limiter for validation attempts (they consume no retries)."""
    settings = get_settings()
    return FixedWindowLimiter(
        redis,
        namespace="personal-info",
        max_hits=settings.personal_info_max_attempts,
        window_seconds=settings.personal_info_attempt_window_seconds,
    )


def get_id_upload_limiter(redis: Redis = Depends(get_redis)) -> FixedWindowLimiter:
    """Separate fixed-window limiter for ID uploads (session and IP keys)."""
    settings = get_settings()
    return FixedWindowLimiter(
        redis,
        namespace="id-document-upload",
        max_hits=settings.id_upload_max_requests,
        window_seconds=settings.id_upload_window_seconds,
    )


def get_selfie_upload_limiter(redis: Redis = Depends(get_redis)) -> FixedWindowLimiter:
    """Separate fixed-window limiter for selfie uploads (session and IP keys)."""
    settings = get_settings()
    return FixedWindowLimiter(
        redis,
        namespace="selfie-upload",
        max_hits=settings.selfie_upload_max_requests,
        window_seconds=settings.selfie_upload_window_seconds,
    )


def _required_action(
    case: VerificationCase | None,
    failure_codes: list[str],
    biometric_failure_codes: list[str] | None = None,
) -> RequiredAction:
    """Map non-sensitive progress to the next client action."""
    if case is None:
        return "NONE"
    if case.status is CaseStatus.VERIFIED:
        return "NONE"
    if case.status is CaseStatus.ID_VERIFICATION_PASSED and case.review_origin == "id":
        return "START_BIOMETRIC"
    biometric_codes = biometric_failure_codes or []
    if ErrorCode.TOTAL_UPLOAD_LIMIT_EXCEEDED.value in {*failure_codes, *biometric_codes}:
        return "NONE"
    if case.status is CaseStatus.BIOMETRIC_AWAITING_SELFIE or (
        case.status is CaseStatus.RESUBMISSION_REQUIRED
        and case.resubmission_group == ResubmissionGroup.BIOMETRIC.value
    ):
        return "CAPTURE_NEW_SELFIE"
    if case.status in {CaseStatus.READY_FOR_ID_VERIFICATION, CaseStatus.RESUBMISSION_REQUIRED}:
        if any(code.startswith(ErrorCode.DATA_MISMATCH.value) for code in failure_codes):
            return "CORRECT_PERSONAL_DATA"
        return "UPLOAD_NEW_ID_IMAGE"
    if case.status in {
        CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        CaseStatus.ID_VERIFICATION_PASSED,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        CaseStatus.BIOMETRIC_VERIFICATION_PASSED,
        CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        CaseStatus.DECISION_IN_PROGRESS,
        CaseStatus.PENDING_MANUAL_REVIEW,
    }:
        return "WAIT"
    return "NONE"


def _verification_outcome(
    case: VerificationCase | None,
) -> Literal["NONE", "VERIFIED", "VERIFICATION_REJECTED", "PENDING_REVIEW"]:
    """Collapse every terminal outcome to one generic, non-sensitive message."""
    if case is None:
        return "NONE"
    if case.status is CaseStatus.VERIFIED:
        return "VERIFIED"
    if case.status is CaseStatus.REJECTED:
        return "VERIFICATION_REJECTED"
    if case.status is CaseStatus.PENDING_MANUAL_REVIEW:
        return "PENDING_REVIEW"
    return "NONE"


def _redirect_outcome(
    entity: VerificationSession,
    case: VerificationCase | None,
) -> RedirectOutcome | None:
    """Map terminal states to the four untrusted client redirect outcomes."""
    if entity.status is SessionStatus.CANCELLED_CONSENT_DECLINED:
        return "cancelled"
    if case is not None:
        if case.status is CaseStatus.VERIFIED:
            return "verified"
        if case.status is CaseStatus.REJECTED:
            return "rejected"
        if case.status is CaseStatus.PENDING_MANUAL_REVIEW:
            return "pending_review"
    # Pre-case rejections (for example retry-limit exhaustion) have no case row.
    if entity.status is SessionStatus.REJECTED:
        return "rejected"
    return None


async def _build_redirect_info(
    session: AsyncSession,
    entity: VerificationSession,
    outcome: RedirectOutcome,
) -> RedirectInfo | None:
    """Build a redirect from the stored allow-listed URL, never from client input."""
    registered_url = entity.return_url
    if not registered_url:
        return None
    with platform_scope():
        bank = await session.get(Bank, entity.bank_id)
    if bank is None or registered_url not in bank.allowed_redirect_urls:
        return None
    parsed = urlsplit(registered_url)
    query = urlencode({"session_id": str(entity.id), "outcome": outcome})
    redirect_url = urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            f"{parsed.query}&{query}" if parsed.query else query,
            "",
        )
    )
    return RedirectInfo(redirect_url=redirect_url)


@bank_router.post(
    "/sessions", response_model=CreateSessionResponse, summary="Start a verification session"
)
async def start_session(
    payload: CreateSessionRequest,
    request: Request,
    bank_app: BankAppContext = Depends(get_bank_app_context),
    session: AsyncSession = Depends(get_db_session),
) -> CreateSessionResponse:
    """Create a session (or reissue a token) for a bank's client_reference."""
    language = payload.language or bank_app.bank.default_language
    creation = await create_bank_session(
        session,
        bank=bank_app.bank,
        api_key_id=bank_app.api_key_id,
        client_reference=payload.client_reference,
        return_url=payload.return_url,
        language=language,
        request=request,
    )
    await session.commit()
    return CreateSessionResponse(
        session_id=creation.session.id,
        launch_token=creation.launch_token,
        launch_url=f"/client/redeem?token={creation.launch_token}",
        expires_at=creation.session.expires_at,
        status=creation.session.status,
        reused=creation.reused,
    )


@client_router.post(
    "/session/redeem", response_model=RedeemResponse, summary="Redeem a launch token"
)
async def redeem_launch_token(
    payload: RedeemRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    limiter: FixedWindowLimiter = Depends(get_redeem_limiter),
) -> RedeemResponse:
    """Atomically consume a single-use token and issue a short-lived client JWT."""
    ip = request.client.host if request.client else "unknown"
    if not await limiter.allow(ip):
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many redemption attempts from this address.",
            status_code=429,
        )

    token_hash = hash_session_token(payload.launch_token)
    consumed = await consume_session_token(session, token_hash)
    if consumed is None:
        existing = await find_session_by_token_hash(session, token_hash)
        now = datetime.now(UTC)
        if existing is not None and existing.used_at is not None:
            code = ErrorCode.SESSION_CONSUMED
            status_code = 409
        elif existing is not None and as_utc(existing.expires_at) <= now:
            code = ErrorCode.SESSION_EXPIRED
            status_code = 409
        else:
            code = ErrorCode.SESSION_INVALID
            status_code = 404
        await record_request(
            session,
            request,
            action=AuditAction.LAUNCH_TOKEN_REJECTED,
            target_type="verification_session",
            target_id=existing.id if existing is not None else None,
            bank_id=existing.bank_id if existing is not None else None,
            actor_type=AuditActorType.SYSTEM,
            metadata={"reason_code": code.value},
        )
        await session.commit()
        raise AppError(code, "The launch token cannot be redeemed.", status_code=status_code)

    await record_request(
        session,
        request,
        action=AuditAction.LAUNCH_TOKEN_REDEEMED,
        target_type="verification_session",
        target_id=consumed.id,
        bank_id=consumed.bank_id,
        actor_type=AuditActorType.SYSTEM,
    )
    await session.commit()
    settings = get_settings()
    return RedeemResponse(
        access_token=create_client_token(consumed.id),
        expires_in=settings.client_token_ttl_seconds,
        session_id=consumed.id,
    )


@client_router.get(
    "/session", response_model=SessionStatusResponse, summary="Poll session progress"
)
async def get_session_status(
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
) -> SessionStatusResponse:
    """Return session/case progress, ID-stage info and stable error codes."""
    entity = context.verification_session
    case = (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()
    attempts = (
        (await session.execute(select(CaseStageAttempt).where(CaseStageAttempt.case_id == case.id)))
        .scalars()
        .all()
        if case is not None
        else []
    )
    document = (
        (
            await session.execute(
                select(Document).where(
                    Document.case_id == case.id,
                    Document.kind == DocumentKind.ID_FRONT,
                    Document.status == DocumentStatus.ACTIVE,
                )
            )
        ).scalar_one_or_none()
        if case is not None
        else None
    )
    settings = get_settings()
    used = {row.stage: row.attempts for row in attempts}
    remaining = {
        stage.value: max(0, settings.max_stage_attempts - used.get(stage, 0))
        for stage in RetryStage
    }
    error_codes = (
        await recent_upload_error_codes(session, target_id=case.id) if case is not None else []
    )
    failure_codes = list(case.id_failure_codes) if case is not None else []
    biometric_failure_codes = list(case.biometric_failure_codes) if case is not None else []
    biometric_remaining = (
        await biometric_attempts_remaining(session, case) if case is not None else {}
    )
    mismatched_fields = list(case.id_mismatched_fields) if case is not None else []
    upload_count = case.id_upload_count if case is not None else 0
    selfie_upload_count = case.selfie_upload_count if case is not None else 0
    redirect_outcome = _redirect_outcome(entity, case)
    redirect = (
        await _build_redirect_info(session, entity, redirect_outcome)
        if redirect_outcome is not None
        else None
    )
    return SessionStatusResponse(
        session_id=entity.id,
        session_status=entity.status,
        case_status=case.status.value if case is not None else None,
        current_step=current_step(entity.status, case.status if case is not None else None),
        retry_counters_remaining=remaining,
        id_document_uploaded=document is not None,
        id_document_version=document.version if document is not None else None,
        last_error_codes=error_codes,
        id_current_stage=case.id_current_stage if case is not None else None,
        id_failure_codes=failure_codes,
        id_mismatched_fields=mismatched_fields,
        biometric_current_stage=case.biometric_current_stage if case is not None else None,
        biometric_failure_codes=biometric_failure_codes,
        biometric_attempts_remaining=biometric_remaining,
        automated_current_stage=(
            AUTOMATED_CLIENT_STAGE if case is not None and case.automated_current_stage else None
        ),
        verification_outcome=_verification_outcome(case),
        total_selfie_uploads=selfie_upload_count,
        required_action=_required_action(case, failure_codes, biometric_failure_codes),
        total_uploads_remaining=max(0, settings.max_total_id_uploads - upload_count),
        expires_at=entity.expires_at,
        return_url=entity.return_url,
        redirect=redirect,
    )


@client_router.get(
    "/session/redirect",
    response_class=RedirectResponse,
    summary="Redirect the applicant to the bank's registered return URL",
)
async def client_session_redirect(
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
) -> RedirectResponse:
    """Redirect to the registered URL with only a session id and generic outcome."""
    entity = context.verification_session
    case = (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()
    outcome = _redirect_outcome(entity, case)
    if outcome is None:
        raise AppError(
            ErrorCode.DECISION_NOT_AVAILABLE,
            "The verification is not finished yet.",
            status_code=409,
        )
    redirect_info = await _build_redirect_info(session, entity, outcome)
    if redirect_info is None:
        raise AppError(
            ErrorCode.SESSION_INVALID,
            "This session has no registered return URL.",
            status_code=409,
        )
    await record(
        session,
        action=AuditAction.CLIENT_REDIRECT_ISSUED.value,
        target_type="verification_session",
        target_id=entity.id,
        bank_id=entity.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata={"session_id": str(entity.id), "outcome": outcome},
    )
    await session.commit()
    return RedirectResponse(redirect_info.redirect_url, status_code=303)


@client_router.get(
    "/consent-notice", response_model=ConsentNotice, summary="Get the consent notice"
)
async def consent_notice(
    lang: str = Query(default="ar", pattern="^(ar|en)$"),
) -> ConsentNotice:
    """Return the current versioned, locally stored notice and its content hash."""
    return get_notice(lang)


@client_router.post("/consent", response_model=ConsentResponse, summary="Record consent")
async def consent(
    payload: ConsentRequest,
    request: Request,
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
) -> ConsentResponse:
    """Accept or decline the notice; the decision is final and idempotent."""
    outcome = await record_consent(
        session,
        entity=context.verification_session,
        decision=payload.decision,
        notice_version=payload.notice_version,
        request=request,
    )
    await session.commit()
    return ConsentResponse(
        session_id=context.verification_session.id,
        decision=outcome.decision,
        session_status=outcome.session_status,
        idempotent=outcome.idempotent,
        return_url=outcome.return_url,
    )


@client_router.post(
    "/personal-info", response_model=PersonalInfoResponse, summary="Submit personal information"
)
async def personal_info(
    payload: PersonalInfoRequest,
    request: Request,
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
    limiter: FixedWindowLimiter = Depends(get_personal_info_limiter),
) -> PersonalInfoResponse:
    """Encrypt PII and create the verification case in one transaction."""
    entity: VerificationSession = context.verification_session
    if not await limiter.allow(str(entity.id)):
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many personal-information submissions for this session.",
            status_code=429,
        )
    outcome = await submit_personal_info(
        session,
        entity=entity,
        payload=payload.model_dump(),
        request=request,
    )
    await session.commit()
    return PersonalInfoResponse(
        session_id=outcome.session_id,
        case_id=outcome.case_id,
        case_status=outcome.case_status.value,
        national_id_masked=outcome.national_id_masked,
        next_step=outcome.next_step,
    )


@client_router.post(
    "/personal-info/correction",
    response_model=PersonalInfoCorrectionResponse,
    summary="Correct personal information and restart ID verification",
)
async def personal_info_correction(
    payload: PersonalInfoRequest,
    request: Request,
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
    limiter: FixedWindowLimiter = Depends(get_personal_info_limiter),
) -> PersonalInfoCorrectionResponse:
    """Validate a full replacement payload and re-dispatch from resubmission."""
    entity: VerificationSession = context.verification_session
    if not await limiter.allow(str(entity.id)):
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many personal-information submissions for this session.",
            status_code=429,
        )
    outcome = await correct_personal_info(
        session,
        entity=entity,
        payload=payload.model_dump(),
        request=request,
    )
    await session.commit()
    return PersonalInfoCorrectionResponse(
        session_id=outcome.session_id,
        case_id=outcome.case_id,
        case_status=outcome.case_status.value,
        national_id_masked=outcome.national_id_masked,
        next_step=outcome.next_step,
        changed_fields=outcome.changed_fields,
    )


@client_router.post(
    "/id-document",
    response_model=IdDocumentUploadResponse,
    summary="Upload one ID-front image",
)
async def id_document(
    request: Request,
    file: UploadFile = File(..., description="One JPEG, PNG or WebP image of the ID front"),
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
    limiter: FixedWindowLimiter = Depends(get_id_upload_limiter),
    store: EncryptedFileStore = Depends(get_document_store),
) -> IdDocumentUploadResponse:
    """Validate, encrypt and persist the portrait-side ID document."""
    entity: VerificationSession = context.verification_session
    session_allowed = await limiter.allow(f"session:{entity.id}")
    ip = request.client.host if request.client else "unknown"
    ip_allowed = await limiter.allow(f"ip:{ip}")
    if not (session_allowed and ip_allowed):
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many ID-document uploads for this session or address.",
            status_code=429,
        )

    case = (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(
            ErrorCode.SESSION_NOT_READY,
            "Personal information must be submitted before uploading a document.",
            status_code=409,
        )

    outcome = await upload_id_document(
        session,
        case=case,
        entity=entity,
        upload=file,
        request=request,
        store=store,
    )
    return IdDocumentUploadResponse(
        document_id=outcome.document_id,
        case_id=outcome.case_id,
        case_status=outcome.case_status.value,
        version=outcome.version,
        checksum_sha256=outcome.checksum_sha256,
        duplicate_document_hash=outcome.duplicate_document_hash,
        next_step=outcome.next_step,
    )


@client_router.post(
    "/biometric/start",
    response_model=BiometricStartResponse,
    summary="Start biometric verification",
)
async def biometric_start(
    request: Request,
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
) -> BiometricStartResponse:
    """Idempotently enter biometric capture after a passed ID check."""
    outcome = await start_biometric_verification(
        session,
        entity=context.verification_session,
        request=request,
    )
    return BiometricStartResponse(
        case_id=outcome.case_id,
        case_status=outcome.case_status.value,
        capture_instructions=list(outcome.capture_instructions),
        attempts_remaining=outcome.attempts_remaining,
        idempotent=outcome.idempotent,
    )


@client_router.post(
    "/selfie", response_model=SelfieUploadResponse, summary="Upload one encrypted selfie"
)
async def selfie_upload(
    request: Request,
    file: UploadFile = File(..., description="One JPEG, PNG or WebP selfie"),
    context: ClientContext = Depends(get_client_session_context),
    session: AsyncSession = Depends(get_db_session),
    limiter: FixedWindowLimiter = Depends(get_selfie_upload_limiter),
    store: EncryptedFileStore = Depends(get_document_store),
) -> SelfieUploadResponse:
    """Validate, encrypt and persist one selfie for liveness and face match."""
    entity: VerificationSession = context.verification_session
    session_allowed = await limiter.allow(f"session:{entity.id}")
    ip = request.client.host if request.client else "unknown"
    ip_allowed = await limiter.allow(f"ip:{ip}")
    if not (session_allowed and ip_allowed):
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many selfie uploads for this session or address.",
            status_code=429,
        )

    case = (
        await session.execute(
            select(VerificationCase).where(VerificationCase.session_id == entity.id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(
            ErrorCode.BIOMETRIC_NOT_ALLOWED,
            "Personal information must be submitted before a selfie upload.",
            status_code=409,
        )

    outcome = await upload_selfie(
        session,
        case=case,
        entity=entity,
        upload=file,
        request=request,
        store=store,
    )
    return SelfieUploadResponse(
        document_id=outcome.document_id,
        case_id=outcome.case_id,
        case_status=outcome.case_status.value,
        version=outcome.version,
        checksum_sha256=outcome.checksum_sha256,
        duplicate_selfie_hash=outcome.duplicate_selfie_hash,
        selfie_equals_id_image=outcome.selfie_equals_id_image,
        next_step=outcome.next_step,
    )
