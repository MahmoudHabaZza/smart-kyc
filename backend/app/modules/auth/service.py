"""Platform-user management (all mutations are audited)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction, AuditActorType, UserRole
from app.core.errors import AppError, ErrorCode
from app.db.tenancy import platform_scope
from app.modules.audit.service import record_audit
from app.modules.auth.models import User
from app.modules.auth.security import hash_password
from app.modules.banks.models import Bank


def _normalise_email(email: str) -> str:
    return email.strip().lower()


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    """Find a user by normalised email (platform-level lookup)."""
    with platform_scope():
        return await session.scalar(select(User).where(User.email == _normalise_email(email)))


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Fetch a user by id (platform-level lookup)."""
    with platform_scope():
        return await session.get(User, user_id)


async def _ensure_bank_exists(session: AsyncSession, bank_id: uuid.UUID) -> None:
    if await session.get(Bank, bank_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "Bank does not exist.", status_code=404)


async def create_user(
    session: AsyncSession,
    *,
    email: str,
    full_name: str,
    password: str,
    role: UserRole,
    bank_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
) -> User:
    """Create a platform user and record ``user.created``."""
    with platform_scope():
        if await get_user_by_email(session, email) is not None:
            raise AppError(ErrorCode.CONFLICT, "Email is already registered.", status_code=409)
        if bank_id is not None:
            await _ensure_bank_exists(session, bank_id)
        user = User(
            id=uuid.uuid4(),
            email=_normalise_email(email),
            full_name=full_name,
            password_hash=hash_password(password),
            role=role,
            bank_id=bank_id,
        )
        session.add(user)
        await session.flush()

    await record_audit(
        session,
        action=AuditAction.USER_CREATED,
        target_type="user",
        target_id=user.id,
        actor_type=AuditActorType.USER if actor_id is not None else AuditActorType.SYSTEM,
        actor_id=actor_id,
        bank_id=bank_id,
        metadata={"role": role.value, "bank_id": str(bank_id) if bank_id else None},
    )
    return user


async def update_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    full_name: str | None = None,
    role: UserRole | None = None,
    bank_id: uuid.UUID | None = None,
) -> User:
    """Update non-secret user fields and record ``user.updated``."""
    with platform_scope():
        user = await session.get(User, user_id)
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "User does not exist.", status_code=404)
        if bank_id is not None:
            await _ensure_bank_exists(session, bank_id)
        changed: list[str] = []
        if full_name is not None and full_name != user.full_name:
            user.full_name = full_name
            changed.append("full_name")
        if role is not None and role != user.role:
            user.role = role
            changed.append("role")
        if bank_id is not None and bank_id != user.bank_id:
            user.bank_id = bank_id
            changed.append("bank_id")
        if changed:
            await session.flush()

    await record_audit(
        session,
        action=AuditAction.USER_UPDATED,
        target_type="user",
        target_id=user.id,
        actor_id=actor_id,
        bank_id=user.bank_id,
        metadata={"changed_fields": sorted(changed)},
    )
    return user


async def suspend_user(session: AsyncSession, user_id: uuid.UUID, *, actor_id: uuid.UUID) -> User:
    """Suspend a user and record ``user.suspended``."""
    with platform_scope():
        user = await session.get(User, user_id)
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "User does not exist.", status_code=404)
        user.is_active = False
        await session.flush()
        bank_id = user.bank_id

    await record_audit(
        session,
        action=AuditAction.USER_SUSPENDED,
        target_type="user",
        target_id=user.id,
        actor_id=actor_id,
        bank_id=bank_id,
        metadata={"is_active": False},
    )
    return user


async def bootstrap_admin(
    session: AsyncSession, *, email: str, full_name: str, password: str
) -> User:
    """Create the first platform admin; refuse if one already exists."""
    with platform_scope():
        existing_admin = await session.scalar(
            select(User).where(User.role == UserRole.PLATFORM_ADMIN)
        )
        if existing_admin is not None:
            raise AppError(
                ErrorCode.CONFLICT,
                "A platform admin already exists; use user management instead.",
                status_code=409,
            )
    return await create_user(
        session,
        email=email,
        full_name=full_name,
        password=password,
        role=UserRole.PLATFORM_ADMIN,
        bank_id=None,
        actor_id=None,
    )
