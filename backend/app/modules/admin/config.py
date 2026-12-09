"""Validated optimistic scoring and verification threshold administration."""

# mypy: disable-error-code=no-untyped-def
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.enums import AuditActorType, UserRole
from app.core.errors import AppError, ErrorCode
from app.db.session import get_db_session
from app.db.tenancy import platform_scope
from app.modules.audit.service import record
from app.modules.auth.deps import AuthContext, require_roles
from app.modules.scoring.defaults import (
    DEFAULT_ID_VERIFICATION_THRESHOLDS,
    DEFAULT_RISK_INDICATOR_ACTIONS,
    validate_biometric_thresholds,
    validate_external_thresholds,
)
from app.modules.scoring.engine import validate_scoring_config
from app.modules.scoring.models import BiometricThreshold, ScoringConfig

router = APIRouter(prefix="/banks", tags=["admin-config"])
admin_only = require_roles(UserRole.PLATFORM_ADMIN)


class ConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1)
    weights: dict[str, float]
    approval_threshold: float
    component_floors: dict[str, float]
    risk_indicator_actions: dict[str, str]
    id_thresholds: dict[str, float]
    biometric_thresholds: dict[str, float]
    external_thresholds: dict[str, Any]


def document(row: ScoringConfig, bio: BiometricThreshold) -> dict[str, Any]:
    decision = row.decision_thresholds
    return {
        "version": row.version,
        "weights": dict(row.weights),
        "approval_threshold": row.approval_threshold,
        "component_floors": dict(decision.get("component_floors", {})),
        "risk_indicator_actions": dict(
            decision.get("risk_indicator_actions", DEFAULT_RISK_INDICATOR_ACTIONS)
        ),
        "id_thresholds": dict(row.id_thresholds),
        "biometric_thresholds": dict(bio.thresholds),
        "external_thresholds": dict(row.external_thresholds),
    }


def digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_id(values: dict[str, float]) -> dict[str, float]:
    if set(values) != set(DEFAULT_ID_VERIFICATION_THRESHOLDS) or any(
        isinstance(v, bool) or not 0 <= v <= 1 for v in values.values()
    ):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            "ID threshold configuration is invalid.",
            status_code=422,
            details={"reason": "invalid_id_thresholds"},
        )
    return {key: float(value) for key, value in values.items()}


async def load(
    session: AsyncSession, bank_id: uuid.UUID
) -> tuple[ScoringConfig, BiometricThreshold]:
    row = await session.scalar(select(ScoringConfig).where(ScoringConfig.bank_id == bank_id))
    bio = await session.scalar(
        select(BiometricThreshold).where(BiometricThreshold.bank_id == bank_id)
    )
    if row is None or bio is None:
        raise AppError(ErrorCode.NOT_FOUND, "Bank configuration not found.", status_code=404)
    return row, bio


@router.get("/{bank_id}/config")
async def get_config(
    bank_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        row, bio = await load(session, bank_id)
        return document(row, bio)


@router.put("/{bank_id}/config")
async def put_config(
    bank_id: uuid.UUID,
    body: ConfigUpdate,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        row, bio = await load(session, bank_id)
        if row.version != body.version:
            raise AppError(ErrorCode.CONFLICT, "Configuration version is stale.", status_code=409)
        old = document(row, bio)
        decision = {
            "component_floors": body.component_floors,
            "risk_indicator_actions": body.risk_indicator_actions,
        }
        validate_scoring_config(body.weights, body.approval_threshold, decision)
        id_values = validate_id(body.id_thresholds)
        bio_values = validate_biometric_thresholds(body.biometric_thresholds)
        external_values = validate_external_thresholds(body.external_thresholds)
        row.weights = body.weights
        row.approval_threshold = body.approval_threshold
        row.decision_thresholds = decision
        row.id_thresholds = id_values
        row.external_thresholds = external_values
        bio.thresholds = bio_values
        submitted = body.model_dump()
        changed = sorted(
            key for key in submitted if key != "version" and old.get(key) != submitted[key]
        )
        await record(
            session,
            action="admin_config_updated",
            target_type="scoring_config",
            target_id=row.id,
            bank_id=bank_id,
            actor_type=AuditActorType.USER,
            actor_id=auth.user.id,
            metadata={
                "changed_keys": changed,
                "old_config_sha256": digest(old),
                "new_config_sha256": digest(submitted),
            },
        )
        try:
            await session.commit()
        except StaleDataError as exc:
            await session.rollback()
            raise AppError(
                ErrorCode.CONFLICT, "Configuration version is stale.", status_code=409
            ) from exc
        return document(row, bio)
