"""Development CLI for per-case mock scenario control.

    python -m app.ai.cli set-scenario --case-id UUID --scenario happy
    python -m app.ai.cli set-scenario --case-id UUID --component ocr --scenario ocr_mismatch
    python -m app.ai.cli list-scenario --case-id UUID
    python -m app.ai.cli clear-scenario --case-id UUID --component all

Writes are refused outside development unless ``ALLOW_MOCK_AI_IN_PROD=true``.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.results import AIComponent
from app.ai.scenario_store import (
    ALL_COMPONENTS,
    clear_override,
    ensure_dev_scenario_edits_allowed,
    get_override,
    set_override,
)
from app.ai.scenarios import parse_scenario
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.cases.models import VerificationCase


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.ai.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    set_cmd = sub.add_parser("set-scenario", help="Set a mock scenario for a case")
    set_cmd.add_argument("--case-id", required=True, type=uuid.UUID)
    set_cmd.add_argument("--scenario", required=True)
    set_cmd.add_argument("--component", default=ALL_COMPONENTS)

    list_cmd = sub.add_parser("list-scenario", help="Show the effective scenario for a case")
    list_cmd.add_argument("--case-id", required=True, type=uuid.UUID)
    list_cmd.add_argument("--component", default=ALL_COMPONENTS)

    clear_cmd = sub.add_parser("clear-scenario", help="Remove an override for a case")
    clear_cmd.add_argument("--case-id", required=True, type=uuid.UUID)
    clear_cmd.add_argument("--component", default=ALL_COMPONENTS)
    return parser


def _validate_component(component: str) -> str:
    if component == ALL_COMPONENTS or component in {item.value for item in AIComponent}:
        return component
    msg = f"Unknown component {component!r}; use 'all' or one of {list(AIComponent)}."
    raise SystemExit(msg)


async def _case_bank_id(session: AsyncSession, case_id: uuid.UUID) -> uuid.UUID:
    with platform_scope():
        case = await session.get(VerificationCase, case_id)
    if case is None:
        msg = f"Verification case {case_id} does not exist."
        raise SystemExit(msg)
    return case.bank_id


async def _run(args: argparse.Namespace) -> None:
    ensure_dev_scenario_edits_allowed()
    component = _validate_component(args.component)
    async with SessionFactory() as session:
        bank_id = await _case_bank_id(session, args.case_id)
        with tenant_scope(bank_id):
            if args.command == "set-scenario":
                scenario = parse_scenario(args.scenario)
                await set_override(
                    session,
                    bank_id=bank_id,
                    case_id=args.case_id,
                    component=component,
                    scenario=scenario,
                )
                await session.commit()
                print(f"set {args.case_id}/{component} -> {scenario.value}")
            elif args.command == "clear-scenario":
                removed = await clear_override(
                    session,
                    bank_id=bank_id,
                    case_id=args.case_id,
                    component=component,
                )
                await session.commit()
                print(f"cleared {args.case_id}/{component}: {removed}")
            else:
                effective = await get_override(
                    session,
                    bank_id=bank_id,
                    case_id=args.case_id,
                    component=component,
                )
                print(
                    f"{args.case_id}/{component} -> {effective.value if effective else 'default'}"
                )


def main(argv: list[str] | None = None) -> None:
    """Argparse entry point."""
    asyncio.run(_run(_parser().parse_args(argv)))


if __name__ == "__main__":
    main()
