"""Bank-facing read access to signed decisions."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction, AuditActorType, DecisionOutcome
from app.core.errors import AppError, ErrorCode
from app.core.time import as_utc
from app.db.session import get_db_session
from app.modules.audit.service import record
from app.modules.banks.deps import BankAppContext, get_bank_app_context
from app.modules.cases.models import VerificationCase
from app.modules.decisions.models import Decision
from app.modules.sessions.models import VerificationSession
from app.modules.signing.payload import parse_expires_at
from app.modules.signing.signer import encode_signature

router = APIRouter(tags=["bank-decisions"])


class DecisionPullResponse(BaseModel):
    """Polling response; signed fields are present only in the FINAL state.

    PENDING and PENDING_REVIEW deliberately carry no payload, signature, kid,
    reason codes or internal scores. The signed payload remains the only
    authoritative decision; a bank must never act on this object alone.
    """

    state: Literal["PENDING", "PENDING_REVIEW", "FINAL"]
    session_id: uuid.UUID
    decision_id: uuid.UUID | None = None
    status: DecisionOutcome | None = None
    kid: str | None = None
    algorithm: str | None = None
    signature: str | None = None
    payload: dict[str, Any] | None = None


def _not_available() -> AppError:
    return AppError(
        ErrorCode.DECISION_NOT_AVAILABLE,
        "No signed decision is available for this session.",
        status_code=404,
    )


@router.get(
    "/bank/sessions/{session_id}/decision",
    response_model=DecisionPullResponse,
    response_model_exclude_none=True,
    summary="Poll a bank session for a signed decision",
)
async def get_signed_decision(
    session_id: uuid.UUID,
    context: BankAppContext = Depends(get_bank_app_context),
    session: AsyncSession = Depends(get_db_session),
) -> DecisionPullResponse:
    """Return PENDING/PENDING_REVIEW, or a FINAL signed payload to verify."""
    del context  # Authentication and tenant scope are the guard; the bank comes from the key.
    # A missing session in this tenant is indistinguishable from a foreign one.
    if await session.get(VerificationSession, session_id) is None:
        raise _not_available()

    decision = (
        await session.execute(select(Decision).where(Decision.session_id == session_id))
    ).scalar_one_or_none()
    if decision is None:
        # Unsigned decisions may not have had their session id back-filled by
        # the signing path; fall back to the case that owns this session.
        case_id = (
            await session.execute(
                select(VerificationCase.id).where(VerificationCase.session_id == session_id)
            )
        ).scalar_one_or_none()
        if case_id is not None:
            decision = (
                await session.execute(select(Decision).where(Decision.case_id == case_id))
            ).scalar_one_or_none()
    if decision is None or decision.signature is None or not decision.payload:
        state: Literal["PENDING", "PENDING_REVIEW"] = (
            "PENDING_REVIEW"
            if decision is not None and decision.decision is DecisionOutcome.PENDING_MANUAL_REVIEW
            else "PENDING"
        )
        return DecisionPullResponse(state=state, session_id=session_id)

    payload = json.loads(decision.payload)
    expiry = parse_expires_at(payload)
    if expiry is not None and datetime.now(UTC) > as_utc(expiry):
        raise _not_available()

    await record(
        session,
        action=AuditAction.DECISION_PULLED_BY_BANK.value,
        target_type="decision",
        target_id=decision.id,
        bank_id=decision.bank_id,
        actor_type=AuditActorType.BANK_APP,
        metadata={
            "decision_id": str(decision.id),
            "session_id": str(decision.session_id),
            "kid": decision.signing_kid or "",
        },
    )
    await session.commit()
    return DecisionPullResponse(
        state="FINAL",
        decision_id=decision.id,
        session_id=cast("uuid.UUID", decision.session_id),
        status=decision.decision,
        kid=decision.signing_kid or "",
        algorithm=decision.signature_algorithm or "Ed25519",
        signature=encode_signature(decision.signature),
        payload=payload,
    )
