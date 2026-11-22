"""Bank session initiation and client-facing verification endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_redis
from app.core.enums import AuditAction, AuditActorType, RetryStage
from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import FixedWindowLimiter
from app.core.time import as_utc
from app.db.session import get_db_session
from app.modules.audit.service import record_request
from app.modules.banks.deps import BankAppContext, get_bank_app_context
from app.modules.cases.models import CaseStageAttempt, VerificationCase
from app.modules.client.deps import ClientContext, get_client_session_context
from app.modules.client.security import create_client_token
from app.modules.client.service import (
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

bank_router = APIRouter(prefix="/bank", tags=["bank"])
client_router = APIRouter(prefix="/client", tags=["client"])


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


class SessionStatusResponse(BaseModel):
    """Progress payload polled by the client frontend."""

    session_id: uuid.UUID
    session_status: SessionStatus
    case_status: str | None
    current_step: str
    retry_counters_remaining: dict[str, int]
    expires_at: datetime
    return_url: str | None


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
    """Return session/case status, current step and remaining retry allowances."""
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
    used = {row.stage: row.attempts for row in attempts}
    settings = get_settings()
    remaining = {
        stage.value: max(0, settings.max_stage_attempts - used.get(stage, 0))
        for stage in RetryStage
    }
    return SessionStatusResponse(
        session_id=entity.id,
        session_status=entity.status,
        case_status=case.status.value if case is not None else None,
        current_step=current_step(entity.status),
        retry_counters_remaining=remaining,
        expires_at=entity.expires_at,
        return_url=entity.return_url,
    )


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
