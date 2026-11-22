"""Central multi-tenancy enforcement.

A context variable holds the active bank for the current unit of work. Every
ORM query touching a :class:`TenantScoped` entity is transparently augmented
with ``WHERE bank_id = <active bank>`` through ``with_loader_criteria`` — this
also covers ``session.get()`` lookups by guessed primary key and relationship
loads. Writes are validated in ``before_flush``; platform maintenance uses
``platform_scope()`` to opt out explicitly.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import chain
from typing import Any

from sqlalchemy import ForeignKey, event, true
from sqlalchemy.orm import Mapped, ORMExecuteState, Session, mapped_column, with_loader_criteria

from app.core.errors import MissingTenantContextError, TenantAccessDeniedError

_PLATFORM_SCOPE = object()
_current_scope: ContextVar[object | None] = ContextVar("ekyc_tenant_scope", default=None)


class TenantScoped:
    """Mixin for every tenant-owned table (``bank_id`` is mandatory)."""

    bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("banks.id", ondelete="CASCADE"), nullable=False, index=True
    )


def current_bank_id() -> uuid.UUID | None:
    """Return the active bank id, or ``None`` outside a tenant/platform scope."""
    scope = _current_scope.get()
    return scope if isinstance(scope, uuid.UUID) else None


def require_bank_id() -> uuid.UUID:
    """Return the active bank id or fail closed."""
    bank_id = current_bank_id()
    if bank_id is None:
        raise MissingTenantContextError()
    return bank_id


@contextmanager
def tenant_scope(bank_id: uuid.UUID) -> Iterator[None]:
    """Bind all tenant-scoped reads/writes in this context to ``bank_id``."""
    token = _current_scope.set(bank_id)
    try:
        yield
    finally:
        _current_scope.reset(token)


@contextmanager
def platform_scope() -> Iterator[None]:
    """Explicitly bypass tenant filtering (platform admins, migrations, jobs)."""
    token = _current_scope.set(_PLATFORM_SCOPE)
    try:
        yield
    finally:
        _current_scope.reset(token)


def _criterion_for_scope(scope: object) -> Any:
    """Build the filter applied to every ``TenantScoped`` mapper at execute time.

    The scope is captured *outside* the lambda: SQLAlchemy analyses the
    callable and rejects Python calls such as ``ContextVar.get()`` inside it.
    """
    if scope is _PLATFORM_SCOPE:
        return lambda entity: true()
    if isinstance(scope, uuid.UUID):
        bank_id = scope
        return lambda entity: entity.bank_id == bank_id

    def _missing_tenant(entity: type[Any]) -> Any:
        raise MissingTenantContextError()

    return _missing_tenant


def _touches_tenant_scoped_entity(execute_state: ORMExecuteState) -> bool:
    """Whether an ORM statement targets at least one ``TenantScoped`` mapper."""
    mappers = list(execute_state.all_mappers)
    if execute_state.bind_mapper is not None:
        mappers.append(execute_state.bind_mapper)
    return any(mapper is not None and issubclass(mapper.class_, TenantScoped) for mapper in mappers)


@event.listens_for(Session, "do_orm_execute")
def _filter_tenant_scoped(execute_state: ORMExecuteState) -> None:
    """Add the bank filter to SELECT/UPDATE/DELETE statements."""
    if not (execute_state.is_select or execute_state.is_update or execute_state.is_delete):
        return

    scope = _current_scope.get()
    if scope is None:
        # Fail closed only for tenant-owned queries; platform/non-tenant
        # entities remain readable without a bank context.
        if _touches_tenant_scoped_entity(execute_state):
            raise MissingTenantContextError()
        return

    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantScoped,
            _criterion_for_scope(scope),
            include_aliases=True,
            propagate_to_loaders=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _enforce_tenant_on_write(session: Session, flush_context: Any, instances: Any) -> None:
    """Fill in, or validate, ``bank_id`` on every tenant-owned row being written."""
    scope = _current_scope.get()
    if scope is _PLATFORM_SCOPE:
        return

    pending = [
        obj
        for obj in chain(session.new, session.dirty, session.deleted)
        if isinstance(obj, TenantScoped)
    ]
    if not pending:
        return
    if not isinstance(scope, uuid.UUID):
        raise MissingTenantContextError()

    for obj in pending:
        if obj.bank_id is None:
            obj.bank_id = scope
        elif obj.bank_id != scope:
            raise TenantAccessDeniedError()
