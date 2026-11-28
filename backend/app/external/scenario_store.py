"""Development-only per-case external service scenario overrides.

Like the AI overrides, these rows contain only identifiers and a scenario
label. Writes are refused outside development by the shared AI demo gate.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.scenario_store import ALL_COMPONENTS, ensure_dev_scenario_edits_allowed
from app.core.errors import AppError, ErrorCode
from app.external.enums import (
    BlacklistScenario,
    ExternalService,
    GovernmentScenario,
    parse_blacklist_scenario,
    parse_government_scenario,
)
from app.external.models import ExternalScenarioOverride

ALL_SERVICES = ALL_COMPONENTS


def _component(service: ExternalService | str) -> str:
    """Return the stored component label, allowing the ``all`` shortcut."""
    if service == ALL_SERVICES:
        return ALL_SERVICES
    return ExternalService(service).value


def _parse(service: str, value: str) -> str:
    """Validate the stored scenario against the selected service."""
    if service == ALL_SERVICES:
        # ``all`` is a demo shortcut: accept either service's scenario list.
        allowed = {item.value for item in GovernmentScenario} | {
            item.value for item in BlacklistScenario
        }
        if value not in allowed:
            allowed_text = ", ".join(sorted(allowed))
            raise AppError(
                ErrorCode.EXTERNAL_SCENARIO_INVALID,
                f"Unknown external scenario {value!r}; allowed values: {allowed_text}.",
                status_code=422,
            )
        return value
    if service == ExternalService.GOVERNMENT.value:
        return parse_government_scenario(value).value
    return parse_blacklist_scenario(value).value


async def get_override(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    service: ExternalService | str,
) -> str | None:
    """Return the service-specific or all-services override for a case."""
    component = _component(service)
    result = await session.execute(
        select(ExternalScenarioOverride).where(
            ExternalScenarioOverride.bank_id == bank_id,
            ExternalScenarioOverride.case_id == case_id,
            ExternalScenarioOverride.component.in_((component, ALL_SERVICES)),
        )
    )
    rows = result.scalars().all()
    if not rows:
        return None
    exact = next((row for row in rows if row.component == component), None)
    selected = exact if exact is not None else rows[0]
    return _parse(selected.component, selected.scenario)


async def set_override(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    service: ExternalService | str,
    scenario: str,
) -> ExternalScenarioOverride:
    """Create or replace one external scenario override row."""
    ensure_dev_scenario_edits_allowed()
    component = _component(service)
    parsed = _parse(component, scenario)
    result = await session.execute(
        select(ExternalScenarioOverride).where(
            ExternalScenarioOverride.bank_id == bank_id,
            ExternalScenarioOverride.case_id == case_id,
            ExternalScenarioOverride.component == component,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = ExternalScenarioOverride(
            bank_id=bank_id,
            case_id=case_id,
            component=component,
            scenario=parsed,
        )
        session.add(row)
    else:
        row.scenario = parsed
    await session.flush()
    return row


async def clear_override(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    service: ExternalService | str,
) -> bool:
    """Delete one override row; return whether anything was removed."""
    ensure_dev_scenario_edits_allowed()
    component = _component(service)
    result = await session.execute(
        select(ExternalScenarioOverride).where(
            ExternalScenarioOverride.bank_id == bank_id,
            ExternalScenarioOverride.case_id == case_id,
            ExternalScenarioOverride.component == component,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    return True


def require_service(service: str) -> ExternalService | str:
    """Validate a CLI service value with a stable error code."""
    if service == ALL_SERVICES:
        return service
    try:
        return ExternalService(service)
    except ValueError as exc:
        allowed = ", ".join([*(item.value for item in ExternalService), ALL_SERVICES])
        raise AppError(
            ErrorCode.EXTERNAL_SCENARIO_INVALID,
            f"Unknown external service {service!r}; allowed values: {allowed}.",
            status_code=422,
        ) from exc
