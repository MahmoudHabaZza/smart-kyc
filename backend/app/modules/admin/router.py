"""Platform administration endpoints."""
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

from app.core.enums import AuditActorType, UserRole
from app.core.errors import AppError, ErrorCode
from app.db.session import get_db_session
from app.db.tenancy import platform_scope
from app.modules.admin.config import router as config_router
from app.modules.admin.mock import router as mock_router
from app.modules.admin.stats import router as stats_router
from app.modules.audit.service import record
from app.modules.auth.deps import AuthContext, require_roles
from app.modules.auth.models import User
from app.modules.auth.security import hash_password
from app.modules.banks.models import Bank, BankApiKey
from app.modules.banks.service import create_api_key, create_bank, revoke_api_key, rotate_api_key
from app.modules.scoring.defaults import (
    DEFAULT_ID_VERIFICATION_THRESHOLDS,
    DEFAULT_RISK_INDICATOR_ACTIONS,
)
from app.modules.scoring.models import BiometricThreshold, ScoringConfig
from app.modules.signing.keys import get_key_ring

router = APIRouter(prefix="/admin", tags=["admin"])
router.include_router(config_router)
router.include_router(mock_router)
router.include_router(stats_router)
admin_only = require_roles(UserRole.PLATFORM_ADMIN)


class BankCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    code: str = Field(min_length=1, max_length=20)
    callback_url: str | None = None
    allowed_redirect_urls: list[str] = Field(default_factory=list)
    default_language: str = "ar"


class BankUpdate(BaseModel):
    is_active: bool | None = None
    callback_url: str | None = None
    allowed_redirect_urls: list[str] | None = None
    default_language: str | None = None


class UserCreate(BaseModel):
    email: str
    full_name: str
    password: str = Field(min_length=12)
    role: UserRole
    bank_id: uuid.UUID | None = None


class PasswordUpdate(BaseModel):
    password: str = Field(min_length=12)


class KeyCreate(BaseModel):
    label: str = Field(default="bank-app", max_length=100)


class BankView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    code: str
    is_active: bool
    allowed_redirect_urls: list[str]
    callback_url: str | None
    default_language: str


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    bank_id: uuid.UUID | None
    email: str
    role: UserRole
    is_active: bool


class ConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    weights: dict[str, float]
    approval_threshold: float
    component_floors: dict[str, float]
    risk_indicator_actions: dict[str, str]
    id_thresholds: dict[str, float]
    biometric_thresholds: dict[str, float]
    external_thresholds: dict[str, Any]


class MockGovInput(BaseModel):
    national_id: str = Field(min_length=1, max_length=64)
    full_name: str = Field(min_length=1, max_length=200)
    date_of_birth: str = Field(min_length=1, max_length=32)
    gender: str = Field(min_length=1, max_length=16)
    registered_address: str | None = Field(default=None, max_length=500)


class MockBlacklistInput(BaseModel):
    national_id: str | None = Field(default=None, max_length=64)
    full_name: str | None = Field(default=None, max_length=200)
    list_type: str
    notes: str | None = Field(default=None, max_length=500)


def _validate_id_thresholds(values: dict[str, float]) -> dict[str, float]:
    if set(values) != set(DEFAULT_ID_VERIFICATION_THRESHOLDS):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            "ID threshold configuration is invalid.",
            status_code=422,
            details={"reason": "unexpected_id_thresholds"},
        )
    if any(isinstance(v, bool) or not 0 <= v <= 1 for v in values.values()):
        raise AppError(
            ErrorCode.SCORING_CONFIG_INVALID,
            "ID threshold configuration is invalid.",
            status_code=422,
            details={"reason": "id_threshold_out_of_range"},
        )
    return {k: float(v) for k, v in values.items()}


def _config_document(row: ScoringConfig, biometric: BiometricThreshold) -> dict[str, Any]:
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
        "biometric_thresholds": dict(biometric.thresholds),
        "external_thresholds": dict(row.external_thresholds),
    }


def _config_hash(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


async def audit(
    session: AsyncSession,
    auth: AuthContext,
    action: str,
    typ: str,
    target: uuid.UUID,
    bank: uuid.UUID | None,
    keys: list[str],
) -> None:
    await record(
        session,
        action=action,
        target_type=typ,
        target_id=target,
        bank_id=bank,
        actor_type=AuditActorType.USER,
        actor_id=auth.user.id,
        metadata={"changed_keys": keys},
    )


@router.post("/banks", response_model=BankView, status_code=201)
async def bank_create(
    body: BankCreate,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        bank = await create_bank(session, **body.model_dump())
        await audit(
            session,
            auth,
            "admin_bank_created",
            "bank",
            bank.id,
            bank.id,
            ["name", "code", "callback_url", "allowed_redirect_urls", "default_language"],
        )
        await session.commit()
        return bank


@router.get("/banks", response_model=list[BankView])
async def bank_list(
    auth: AuthContext = Depends(admin_only), session: AsyncSession = Depends(get_db_session)
):
    with platform_scope():
        return list((await session.scalars(select(Bank).order_by(Bank.name))).all())


@router.get("/banks/{bank_id}", response_model=BankView)
async def bank_get(
    bank_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        bank = await session.get(Bank, bank_id)
        if bank is None:
            raise AppError(ErrorCode.NOT_FOUND, "Bank not found.", status_code=404)
        return bank


@router.patch("/banks/{bank_id}", response_model=BankView)
async def bank_update(
    bank_id: uuid.UUID,
    body: BankUpdate,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    changes = body.model_dump(exclude_unset=True)
    if "default_language" in changes and changes["default_language"] not in {"ar", "en"}:
        raise AppError(ErrorCode.INVALID_LANGUAGE, "Language must be 'ar' or 'en'.")
    if changes.get("callback_url"):
        from app.modules.delivery.ssrf import validate_callback_url_for_storage

        validate_callback_url_for_storage(changes["callback_url"])
    with platform_scope():
        bank = await session.get(Bank, bank_id)
        if bank is None:
            raise AppError(ErrorCode.NOT_FOUND, "Bank not found.", status_code=404)
        for key, value in changes.items():
            setattr(bank, key, value)
        await audit(session, auth, "admin_bank_updated", "bank", bank.id, bank.id, list(changes))
        await session.commit()
        return bank


@router.post("/banks/{bank_id}/keys", status_code=201)
async def key_create(
    bank_id: uuid.UUID,
    body: KeyCreate,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        if await session.get(Bank, bank_id) is None:
            raise AppError(ErrorCode.NOT_FOUND, "Bank not found.", status_code=404)
        row, raw = await create_api_key(
            session, bank_id=bank_id, label=body.label, actor_id=auth.user.id
        )
        await session.commit()
        return {"id": row.id, "key": raw, "prefix": row.key_prefix}


@router.get("/banks/{bank_id}/keys")
async def key_list(
    bank_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        rows = (
            await session.scalars(select(BankApiKey).where(BankApiKey.bank_id == bank_id))
        ).all()
        return [
            {
                "id": r.id,
                "prefix": r.key_prefix,
                "status": "active" if r.is_active else "revoked",
                "last_used_at": r.last_used_at,
            }
            for r in rows
        ]


@router.post("/keys/{key_id}/rotate", status_code=201)
async def key_rotate(
    key_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        row, raw = await rotate_api_key(session, key_id, auth.user.id)
        await session.commit()
        return {"id": row.id, "key": raw, "prefix": row.key_prefix}


@router.post("/keys/{key_id}/revoke")
async def key_revoke(
    key_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        row = await revoke_api_key(session, key_id, auth.user.id)
        await session.commit()
        return {"id": row.id, "status": "revoked"}


@router.post("/users", response_model=UserView, status_code=201)
async def user_create(
    body: UserCreate,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    if (body.role == UserRole.BANK_REVIEWER) != (body.bank_id is not None):
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "Reviewers must have a bank; platform users cannot."
        )
    with platform_scope():
        if body.bank_id is not None and await session.get(Bank, body.bank_id) is None:
            raise AppError(ErrorCode.NOT_FOUND, "Bank not found.", status_code=404)
        user = User(
            email=body.email.lower(),
            full_name=body.full_name,
            password_hash=hash_password(body.password),
            role=body.role,
            bank_id=body.bank_id,
        )
        session.add(user)
        await session.flush()
        await audit(
            session,
            auth,
            "admin_user_created",
            "user",
            user.id,
            user.bank_id,
            ["email", "full_name", "role", "bank_id"],
        )
        await session.commit()
        return user


@router.get("/users", response_model=list[UserView])
async def user_list(
    auth: AuthContext = Depends(admin_only), session: AsyncSession = Depends(get_db_session)
):
    with platform_scope():
        return list((await session.scalars(select(User).order_by(User.email))).all())


@router.patch("/users/{user_id}/status", response_model=UserView)
async def user_status(
    user_id: uuid.UUID,
    active: bool,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        user = await session.get(User, user_id)
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "User not found.", status_code=404)
        user.is_active = active
        await audit(
            session, auth, "admin_user_status_changed", "user", user.id, user.bank_id, ["is_active"]
        )
        await session.commit()
        return user


@router.put("/users/{user_id}/password", status_code=204)
async def user_password(
    user_id: uuid.UUID,
    body: PasswordUpdate,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    with platform_scope():
        user = await session.get(User, user_id)
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "User not found.", status_code=404)
        user.password_hash = hash_password(body.password)
        await audit(
            session,
            auth,
            "admin_user_password_changed",
            "user",
            user.id,
            user.bank_id,
            ["password_hash"],
        )
        await session.commit()


@router.get("/signing-keys")
async def signing_keys(auth: AuthContext = Depends(admin_only)):
    ring = get_key_ring()
    return {
        "keys": [
            {"kid": key.kid, "status": "active" if key.kid == ring.active_kid else "published"}
            for key in ring.keys.values()
        ]
    }
