"""Operator commands for repairing manual review queue state."""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from app.db.session import SessionFactory, engine
from app.db.tenancy import platform_scope
from app.modules.banks.models import Bank
from app.modules.review.service import backfill_pending_review_tasks


async def _backfill() -> int:
    total = 0
    async with SessionFactory() as session:
        with platform_scope():
            bank_ids = list((await session.scalars(select(Bank.id))).all())
        for bank_id in bank_ids:
            total += await backfill_pending_review_tasks(session, bank_id)
        with platform_scope():
            await session.commit()
    await engine.dispose()
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.modules.review.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("backfill", help="create missing tasks for pending review cases")
    args = parser.parse_args(argv)
    if args.command == "backfill":
        print(f"review_tasks_created={asyncio.run(_backfill())}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
