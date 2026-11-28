"""Bank-facing read access to signed decisions."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, cast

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
from app.modules.decisions.models import Decision
from app.modules.signing.payload import parse_expires_at
from app.modules.signing.signer import encode_signature

router = APIRouter(tags=["bank-decisions"])


class SignedDecisionResponse(BaseModel):
    """The canonical payload plus the signature a bank verifies independently."""

    decision_id: uuid.UUID
    session_id: uuid.UUID
    status: DecisionOutcome
    kid: str
    algorithm: str
    signature: str
    payload: dict[str, Any]


def _not_available() -> AppError:
    return AppError(
        ErrorCode.DECISION_NOT_AVAILABLE,
        "No signed decision is available for this session.",
        status_code=404,
    )


@router.get(
    "/bank/sessions/{session_id}/decision",
    response_model=SignedDecisionResponse,
    summary="Pull one signed decision for a bank session",
)
async def get_signed_decision(
    session_id: uuid.UUID,
    context: BankAppContext = Depends(get_bank_app_context),
    session: AsyncSession = Depends(get_db_session),
) -> SignedDecisionResponse:
    """Return an unexpired signed decision in the authenticated bank's scope."""
    del context  # Authentication and tenant scope are the guard; the bank comes from the key.
    decision = (
        await session.execute(select(Decision).where(Decision.session_id == session_id))
    ).scalar_one_or_none()
    if decision is None or decision.signature is None or not decision.payload:
        raise _not_available()
    payload = json.loads(decision.payload)
    expiry = parse_expires_at(payload)
    if expiry is not None and datetime.now(UTC) > as_utc(expiry):
        raise _not_available()

    await record(
        session,
        action=AuditAction.DECISION_PULLED.value,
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
    return SignedDecisionResponse(
        decision_id=decision.id,
        session_id=cast("uuid.UUID", decision.session_id),
        status=decision.decision,
        kid=decision.signing_kid or "",
        algorithm=decision.signature_algorithm or "Ed25519",
        signature=encode_signature(decision.signature),
        payload=payload,
    )
