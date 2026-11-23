"""Mock-only side-channel used by ``invoke_ai``.

This context is deliberately outside every provider interface. It lets the
deterministic mocks return OCR fields matching the entered case data and select
a scenario without ever receiving the case id or PII as a function argument.
Real providers never import this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass

from app.ai.scenarios import MockScenario


@dataclass(frozen=True)
class MockContext:
    """Ephemeral, in-process control data for mock providers only."""

    scenario: MockScenario
    expected_fields: Mapping[str, str] | None = None


_mock_context: ContextVar[MockContext | None] = ContextVar("ai_mock_context", default=None)


def set_mock_context(context: MockContext) -> Token[MockContext | None]:
    return _mock_context.set(context)


def reset_mock_context(token: Token[MockContext | None]) -> None:
    _mock_context.reset(token)


def current_mock_context() -> MockContext | None:
    return _mock_context.get()
