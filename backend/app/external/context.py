"""Wrapper-only controls for deterministic external mocks.

The fields in ``expected_fields`` are never method arguments to a provider and
never leave this process. They exist so dev-only scenarios such as
``mismatch_dob`` can synthesise a response without the client sending extra PII.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class ExternalMockContext:
    scenario: str | None = None
    expected_fields: Mapping[str, str] | None = None
    # Wrapper-only database handle used by the in-process mock clients. It is
    # never a provider argument, never logged, and never persisted.
    session: AsyncSession | None = None


_context: ContextVar[ExternalMockContext | None] = ContextVar("external_mock_context", default=None)


def set_external_mock_context(context: ExternalMockContext) -> Token[ExternalMockContext | None]:
    return _context.set(context)


def reset_external_mock_context(token: Token[ExternalMockContext | None]) -> None:
    _context.reset(token)


def current_external_mock_context() -> ExternalMockContext | None:
    return _context.get()
