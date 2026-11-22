"""Authentication endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_redis
from app.core.enums import AuditAction
from app.core.errors import AppError, ErrorCode
from app.db.session import get_db_session
from app.db.tenancy import platform_scope
from app.modules.audit.service import record_request
from app.modules.auth.deps import AuthContext, get_current_user
from app.modules.auth.rate_limit import LoginRateLimiter
from app.modules.auth.security import (
    create_access_token,
    verify_dummy_password,
    verify_password,
)
from app.modules.auth.service import get_user_by_email
from app.modules.banks.models import Bank

router = APIRouter(prefix="/auth", tags=["auth"])

_GENERIC_LOGIN_ERROR = "Invalid email or password."


class LoginRequest(BaseModel):
    """Email/password credentials."""

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class LoginResponse(BaseModel):
    """Short-lived bearer token (refresh tokens are intentionally deferred)."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int


class MeResponse(BaseModel):
    """Minimal identity payload for the current token."""

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    bank_id: uuid.UUID | None
    is_active: bool


def get_login_rate_limiter(redis: Redis = Depends(get_redis)) -> LoginRateLimiter:
    """Build the Redis-backed limiter from settings."""
    settings = get_settings()
    return LoginRateLimiter(
        redis,
        max_failures=settings.login_max_failures,
        failure_window_seconds=settings.login_failure_window_seconds,
        lockout_seconds=settings.login_lockout_seconds,
    )


@router.post("/login", response_model=LoginResponse, summary="Authenticate a platform user")
async def login(
    payload: LoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    limiter: LoginRateLimiter = Depends(get_login_rate_limiter),
) -> LoginResponse:
    """Verify credentials, throttle failures and return a short-lived JWT."""
    ip = request.client.host if request.client else "unknown"
    email = payload.email.strip().lower()

    if await limiter.is_locked(ip, email):
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many failed login attempts. Try again later.",
            status_code=429,
        )

    user = await get_user_by_email(session, email)
    if user is not None:
        password_ok = verify_password(user.password_hash, payload.password)
    else:
        verify_dummy_password(payload.password)
        password_ok = False
    if user is None or not password_ok or not user.is_active:
        locked_now = await limiter.record_failure(ip, email)
        await record_request(
            session,
            request,
            action=AuditAction.LOCKOUT if locked_now else AuditAction.LOGIN_FAILURE,
            target_type="user",
            target_id=user.id if user is not None else None,
            bank_id=user.bank_id if user is not None else None,
            metadata={"reason_code": "INVALID_CREDENTIALS_OR_INACTIVE"},
        )
        await session.commit()
        if locked_now:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "Too many failed login attempts. Try again later.",
                status_code=429,
            )
        raise AppError(
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            _GENERIC_LOGIN_ERROR,
            status_code=401,
        )

    bank_id = user.bank_id
    if bank_id is not None:
        with platform_scope():
            bank = await session.get(Bank, bank_id)
        if bank is None or not bank.is_active:
            locked_now = await limiter.record_failure(ip, email)
            await record_request(
                session,
                request,
                action=AuditAction.LOCKOUT if locked_now else AuditAction.LOGIN_FAILURE,
                target_type="user",
                target_id=user.id,
                bank_id=bank_id,
                metadata={"reason_code": "BANK_INACTIVE"},
            )
            await session.commit()
            if locked_now:
                raise AppError(
                    ErrorCode.RATE_LIMITED,
                    "Too many failed login attempts. Try again later.",
                    status_code=429,
                )
            raise AppError(
                ErrorCode.AUTH_INVALID_CREDENTIALS,
                _GENERIC_LOGIN_ERROR,
                status_code=401,
            )

    await limiter.clear(ip, email)
    await record_request(
        session,
        request,
        action=AuditAction.LOGIN_SUCCESS,
        target_type="user",
        target_id=user.id,
        bank_id=bank_id,
    )
    await session.commit()
    settings = get_settings()
    return LoginResponse(
        access_token=create_access_token(user.id, user.role),
        expires_in=settings.jwt_access_token_ttl_seconds,
    )


@router.get("/me", response_model=MeResponse, summary="Describe the current user")
async def me(auth: AuthContext = Depends(get_current_user)) -> MeResponse:
    """Return the authenticated user's DB-sourced identity."""
    user = auth.user
    return MeResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.value,
        bank_id=auth.bank_id,
        is_active=user.is_active,
    )
