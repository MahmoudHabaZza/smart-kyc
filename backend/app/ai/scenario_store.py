"""Development-only per-case mock scenario overrides.

The table contains no PII: only case/bank identifiers, an optional component
name and a scenario label. It is tenant-scoped like the case it controls, and
writes are refused outside development by the CLI and by this helper.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.ai.scenarios import MockScenario, parse_scenario
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped

ALL_COMPONENTS = "all"


class AiScenarioOverride(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """A dev-only scenario selection for one case and AI component."""

    __tablename__ = "ai_scenario_overrides"
    __table_args__ = (
        UniqueConstraint("case_id", "component", name="uq_ai_scenario_override_target"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    component: Mapped[str] = mapped_column(String(64), nullable=False, default=ALL_COMPONENTS)
    scenario: Mapped[str] = mapped_column(String(64), nullable=False)


def ensure_dev_scenario_edits_allowed() -> None:
    """Refuse scenario writes outside development unless demo flag is set."""
    settings = get_settings()
    if settings.environment != "development" and not settings.allow_mock_ai_in_prod:
        msg = "Mock scenario selection is only available in development."
        raise AppError(ErrorCode.FORBIDDEN, msg, status_code=403)


async def get_override(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    component: str,
) -> MockScenario | None:
    """Return the component-specific or all-components override for a case."""
    result = await session.execute(
        select(AiScenarioOverride).where(
            AiScenarioOverride.bank_id == bank_id,
            AiScenarioOverride.case_id == case_id,
            AiScenarioOverride.component.in_((component, ALL_COMPONENTS)),
        )
    )
    rows = result.scalars().all()
    if not rows:
        return None
    exact = next((row for row in rows if row.component == component), None)
    selected = exact if exact is not None else rows[0]
    return parse_scenario(selected.scenario)


async def set_override(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    component: str,
    scenario: MockScenario | str,
) -> AiScenarioOverride:
    """Create or replace one override row."""
    ensure_dev_scenario_edits_allowed()
    parsed = parse_scenario(scenario)
    result = await session.execute(
        select(AiScenarioOverride).where(
            AiScenarioOverride.bank_id == bank_id,
            AiScenarioOverride.case_id == case_id,
            AiScenarioOverride.component == component,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = AiScenarioOverride(
            bank_id=bank_id,
            case_id=case_id,
            component=component,
            scenario=parsed.value,
        )
        session.add(row)
    else:
        row.scenario = parsed.value
    await session.flush()
    return row


async def clear_override(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    component: str,
) -> bool:
    """Delete one override row; return whether anything was removed."""
    ensure_dev_scenario_edits_allowed()
    result = await session.execute(
        select(AiScenarioOverride).where(
            AiScenarioOverride.bank_id == bank_id,
            AiScenarioOverride.case_id == case_id,
            AiScenarioOverride.component == component,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    return True
