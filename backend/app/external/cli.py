"""Development CLI for per-case external service scenarios.

    python -m app.external.cli set-scenario --case-id UUID --service government --scenario match
    python -m app.external.cli set-scenario --case-id UUID --service blacklist --scenario id_match
    python -m app.external.cli list-scenario --case-id UUID
    python -m app.external.cli clear-scenario --case-id UUID --service blacklist

Writes reuse the AI demo gate and are refused outside development unless
``ALLOW_MOCK_AI_IN_PROD=true``.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope, tenant_scope
from app.external.enums import parse_scenario
from app.external.models import MockBlacklistEntry, MockGovRecord
from app.external.scenario_store import (
    ALL_SERVICES,
    clear_override,
    get_override,
    require_service,
    set_override,
)
from app.modules.cases.models import VerificationCase


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("seed-demo", help="idempotently add fake demo reference rows")
    for name in ("set-scenario", "clear-scenario"):
        sub = subparsers.add_parser(name)
        sub.add_argument("--case-id", required=True, type=uuid.UUID)
        sub.add_argument(
            "--service",
            required=True,
            choices=["government", "blacklist", ALL_SERVICES],
        )
        if name == "set-scenario":
            sub.add_argument("--scenario", required=True)
    listing = subparsers.add_parser("list-scenario")
    listing.add_argument("--case-id", required=True, type=uuid.UUID)
    return parser


async def _case_bank_id(session: AsyncSession, case_id: uuid.UUID) -> uuid.UUID:
    with platform_scope():
        case = (
            await session.execute(select(VerificationCase).where(VerificationCase.id == case_id))
        ).scalar_one_or_none()
    if case is None:
        msg = "Case not found."
        raise SystemExit(msg)
    return case.bank_id


async def _run(args: argparse.Namespace) -> None:
    async with SessionFactory() as session:
        if args.command == "seed-demo":
            settings = get_settings()
            if (
                settings.environment in {"staging", "production"}
                and not settings.allow_mock_data_in_nondev
            ):
                raise SystemExit("Mock demo seeding is disabled in this environment.")
            with platform_scope():
                ids = ("000000000001", "000000000002")
                for national_id, name, dob, gender in (
                    (ids[0], "DEMO PERSON ALPHA", "1990-01-01", "male"),
                    (ids[1], "DEMO PERSON BETA", "1992-02-02", "female"),
                ):
                    exists = await session.scalar(
                        select(MockGovRecord.id).where(MockGovRecord.national_id == national_id)
                    )
                    if exists is None:
                        session.add(
                            MockGovRecord(
                                national_id=national_id,
                                full_name=name,
                                date_of_birth=dob,
                                gender=gender,
                                registered_address="DEMO ADDRESS ONLY",
                            )
                        )
                bl = await session.scalar(
                    select(MockBlacklistEntry.id).where(MockBlacklistEntry.national_id == ids[1])
                )
                if bl is None:
                    session.add(
                        MockBlacklistEntry(
                            national_id=ids[1],
                            full_name="DEMO PERSON BETA",
                            list_type="financial_compliance",
                            notes="FAKE DEMO ENTRY",
                        )
                    )
                await session.commit()
            print("demo mock records seeded (idempotent; fake data only)")
            return
        bank_id = await _case_bank_id(session, args.case_id)
        with tenant_scope(bank_id):
            if args.command == "set-scenario":
                service = require_service(args.service)
                scenario = (
                    args.scenario
                    if service == ALL_SERVICES
                    else parse_scenario(service, args.scenario)
                )
                await set_override(
                    session,
                    bank_id=bank_id,
                    case_id=args.case_id,
                    service=service,
                    scenario=scenario,
                )
                await session.commit()
                print(f"set {args.service} scenario to {scenario}")
            elif args.command == "clear-scenario":
                removed = await clear_override(
                    session,
                    bank_id=bank_id,
                    case_id=args.case_id,
                    service=require_service(args.service),
                )
                await session.commit()
                print(f"cleared: {removed}")
            else:
                for service in ("government", "blacklist"):
                    value = await get_override(
                        session, bank_id=bank_id, case_id=args.case_id, service=service
                    )
                    print(f"{service}: {value or 'default'}")


def main(argv: list[str] | None = None) -> None:
    """CLI entry point."""
    asyncio.run(_run(_parser().parse_args(argv)))


if __name__ == "__main__":
    main()
