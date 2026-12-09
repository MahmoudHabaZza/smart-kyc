"""Authentication and RBAC dependencies.

The bank used for tenant scoping is always read from the persisted user row —
never from the JWT claim, which is informational only.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import UserRole
from app.core.errors import AppError, ErrorCode
from app.db.session import get_db_session
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.auth.models import User
from app.modules.auth.security import decode_access_token
from app.modules.banks.models import Bank

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    """The authenticated user plus the tenant derived from the database."""

    user: User
    bank_id: uuid.UUID | None


async def _load_active_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    """Load a user and reject inactive users or users of suspended banks."""
    with platform_scope():
        user = await session.get(User, user_id)
        if user is None or not user.is_active:
            raise AppError(
                ErrorCode.AUTH_ACCOUNT_INACTIVE,
                "This account is not active.",
                status_code=403,
            )
        if user.bank_id is not None:
            bank = await session.get(Bank, user.bank_id)
            if bank is None or not bank.is_active:
                raise AppError(
                    ErrorCode.AUTH_ACCOUNT_INACTIVE,
                    "This account's bank is not active.",
                    status_code=403,
                )
    return user


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> AsyncIterator[AuthContext]:
    """Validate the bearer token, load the user, and set reviewer tenancy."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        if x_api_key:
            raise AppError(
                ErrorCode.FORBIDDEN,
                "Bank API keys cannot access staff endpoints.",
                status_code=403,
            )
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "Authentication credentials are required.",
            status_code=401,
        )
    try:
        payload = decode_access_token(credentials.credentials)
    except AppError:
        from app.modules.client.security import decode_client_token

        try:
            decode_client_token(credentials.credentials)
        except AppError:
            raise
        raise AppError(
            ErrorCode.FORBIDDEN,
            "Client sessions cannot access staff endpoints.",
            status_code=403,
        ) from None
    user = await _load_active_user(session, payload.user_id)

    if user.bank_id is None:
        yield AuthContext(user=user, bank_id=None)
        return
    with tenant_scope(user.bank_id):
        yield AuthContext(user=user, bank_id=user.bank_id)


def require_roles(*roles: UserRole) -> Callable[..., Awaitable[AuthContext]]:
    """Build a dependency allowing only the supplied roles."""

    async def role_dependency(
        auth: AuthContext = Depends(get_current_user),
    ) -> AuthContext:
        if auth.user.role not in roles:
            raise AppError(
                ErrorCode.FORBIDDEN,
                "Your role does not permit this operation.",
                status_code=403,
            )
        return auth

    return role_dependency
