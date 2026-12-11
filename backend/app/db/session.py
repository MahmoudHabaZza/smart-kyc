"""Async SQLAlchemy engine, session factory and FastAPI session dependency."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db import tenancy as _tenancy  # noqa: F401  # registers the ORM tenant guards
from app.db import transaction as _transaction  # noqa: F401  # registers after-commit hooks

settings = get_settings()


def _echo_enabled(*, debug: bool, environment: str) -> bool:
    """Keep SQL echo restricted to explicitly enabled development runs."""
    return debug and environment == "development"


engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout_seconds,
    echo=_echo_enabled(debug=settings.debug, environment=settings.environment),
    hide_parameters=True,
    connect_args={
        "server_settings": {
            "idle_in_transaction_session_timeout": str(settings.db_idle_transaction_timeout_ms)
        }
    }
    if settings.database_url.startswith("postgresql+")
    else {},
)

SessionFactory = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Yield a transaction-scoped session, rolling back on unexpected errors."""
    async with SessionFactory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
