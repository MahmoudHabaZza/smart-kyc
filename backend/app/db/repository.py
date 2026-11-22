"""Repository layer that makes tenant isolation the default, not an afterthought."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Generic, Protocol, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import TenantAccessDeniedError
from app.db.tenancy import require_bank_id


class _ScopedColumns(Protocol):
    """Columns every tenant repository relies on."""

    id: uuid.UUID
    created_at: datetime
    bank_id: uuid.UUID


ModelT = TypeVar("ModelT", bound=_ScopedColumns)


class TenantRepository(Generic[ModelT]):
    """Base repository for tenant-owned entities.

    The session-level ``with_loader_criteria`` hook does the real filtering;
    this class adds an explicit identity check so an object already present in
    the identity map can never leak across a tenant boundary either.
    """

    model: type[ModelT]

    def __init__(self, session: AsyncSession, model: type[ModelT] | None = None) -> None:
        self.session = session
        if model is not None:
            self.model = model

    async def get(self, id_: uuid.UUID, *, for_update: bool = False) -> ModelT | None:
        """Fetch by primary key; ``None`` when it does not belong to this bank."""
        id_column: Any = self.model.id
        stmt = select(self.model).where(id_column == id_)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        obj = result.scalar_one_or_none()
        if obj is not None:
            self._assert_same_tenant(obj)
        return obj

    async def list(self, *, limit: int = 100, offset: int = 0, **filters: Any) -> Sequence[ModelT]:
        """List rows, optionally filtered by additional column values."""
        stmt = select(self.model)
        for key, value in filters.items():
            stmt = stmt.where(getattr(self.model, key) == value)
        created_column: Any = self.model.created_at
        stmt = stmt.order_by(created_column).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return tuple(result.scalars().all())

    async def add(self, obj: ModelT) -> ModelT:
        """Stage and flush a new row, letting the guard assign/validate bank_id."""
        self._assert_same_tenant(obj, creating=True)
        self.session.add(obj)
        await self.session.flush()
        return obj

    @staticmethod
    def _assert_same_tenant(obj: ModelT, *, creating: bool = False) -> None:
        bank_id = require_bank_id()
        row_bank_id: uuid.UUID | None = getattr(obj, "bank_id", None)
        if creating and row_bank_id is None:
            obj.bank_id = bank_id
            return
        if row_bank_id != bank_id:
            raise TenantAccessDeniedError()
