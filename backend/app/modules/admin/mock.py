"""Demo-only CRUD for the platform-scoped fake reference datasets."""

# mypy: disable-error-code=no-untyped-def
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import AuditActorType, UserRole
from app.core.errors import AppError, ErrorCode
from app.db.session import get_db_session
from app.db.tenancy import platform_scope
from app.external.models import BLACKLIST_LIST_TYPES, MockBlacklistEntry, MockGovRecord
from app.modules.audit.service import record
from app.modules.auth.deps import AuthContext, require_roles

router = APIRouter(prefix="/mock", tags=["admin-mock"])
admin_only = require_roles(UserRole.PLATFORM_ADMIN)


class GovInput(BaseModel):
    national_id: str = Field(min_length=1, max_length=64)
    full_name: str = Field(min_length=1, max_length=200)
    date_of_birth: str = Field(min_length=1, max_length=32)
    gender: str = Field(min_length=1, max_length=16)
    registered_address: str | None = Field(default=None, max_length=500)


class BlacklistInput(BaseModel):
    national_id: str | None = Field(default=None, max_length=64)
    full_name: str | None = Field(default=None, max_length=200)
    list_type: str
    notes: str | None = Field(default=None, max_length=500)


def guard() -> None:
    s = get_settings()
    if s.environment in {"staging", "production"} and not s.allow_mock_data_in_nondev:
        raise AppError(ErrorCode.FORBIDDEN, "Mock data mutations are disabled.", status_code=403)


async def audit(session: AsyncSession, auth: AuthContext, table: str, target: uuid.UUID) -> None:
    await record(
        session,
        action="admin_mock_data_changed",
        target_type=table,
        target_id=target,
        actor_type=AuditActorType.USER,
        actor_id=auth.user.id,
    )


@router.get("/gov-records")
async def gov_list(
    auth: AuthContext = Depends(admin_only), session: AsyncSession = Depends(get_db_session)
):
    with platform_scope():
        rows = (await session.scalars(select(MockGovRecord))).all()
        return [
            {
                "id": r.id,
                "national_id": r.national_id,
                "full_name": r.full_name,
                "date_of_birth": r.date_of_birth,
                "gender": r.gender,
                "registered_address": r.registered_address,
            }
            for r in rows
        ]


@router.post("/gov-records", status_code=201)
async def gov_create(
    body: GovInput,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    guard()
    with platform_scope():
        row = MockGovRecord(**body.model_dump())
        session.add(row)
        await session.flush()
        await audit(session, auth, "mock_gov_record", row.id)
        await session.commit()
        return {"id": row.id}


@router.put("/gov-records/{row_id}")
async def gov_update(
    row_id: uuid.UUID,
    body: GovInput,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    guard()
    with platform_scope():
        row = await session.get(MockGovRecord, row_id)
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "Mock record not found.", status_code=404)
        for k, v in body.model_dump().items():
            setattr(row, k, v)
        await audit(session, auth, "mock_gov_record", row.id)
        await session.commit()
        return {"id": row.id}


@router.delete("/gov-records/{row_id}", status_code=204)
async def gov_delete(
    row_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    guard()
    with platform_scope():
        row = await session.get(MockGovRecord, row_id)
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "Mock record not found.", status_code=404)
        await audit(session, auth, "mock_gov_record", row.id)
        await session.delete(row)
        await session.commit()


@router.get("/blacklist-entries")
async def bl_list(
    auth: AuthContext = Depends(admin_only), session: AsyncSession = Depends(get_db_session)
):
    with platform_scope():
        rows = (await session.scalars(select(MockBlacklistEntry))).all()
        return [
            {
                "id": r.id,
                "national_id": r.national_id,
                "full_name": r.full_name,
                "list_type": r.list_type,
                "notes": r.notes,
            }
            for r in rows
        ]


@router.post("/blacklist-entries", status_code=201)
async def bl_create(
    body: BlacklistInput,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    guard()
    if not body.national_id and not body.full_name:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Provide an ID or name.", status_code=422)
    if body.list_type not in BLACKLIST_LIST_TYPES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Invalid list type.", status_code=422)
    with platform_scope():
        row = MockBlacklistEntry(**body.model_dump())
        session.add(row)
        await session.flush()
        await audit(session, auth, "mock_blacklist_entry", row.id)
        await session.commit()
        return {"id": row.id}


@router.put("/blacklist-entries/{row_id}")
async def bl_update(
    row_id: uuid.UUID,
    body: BlacklistInput,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    guard()
    if not body.national_id and not body.full_name:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Provide an ID or name.", status_code=422)
    if body.list_type not in BLACKLIST_LIST_TYPES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Invalid list type.", status_code=422)
    with platform_scope():
        row = await session.get(MockBlacklistEntry, row_id)
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "Mock entry not found.", status_code=404)
        for k, v in body.model_dump().items():
            setattr(row, k, v)
        await audit(session, auth, "mock_blacklist_entry", row.id)
        await session.commit()
        return {"id": row.id}


@router.delete("/blacklist-entries/{row_id}", status_code=204)
async def bl_delete(
    row_id: uuid.UUID,
    auth: AuthContext = Depends(admin_only),
    session: AsyncSession = Depends(get_db_session),
):
    guard()
    with platform_scope():
        row = await session.get(MockBlacklistEntry, row_id)
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "Mock entry not found.", status_code=404)
        await audit(session, auth, "mock_blacklist_entry", row.id)
        await session.delete(row)
        await session.commit()
