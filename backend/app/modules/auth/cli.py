"""Operator CLI for bank reviewer accounts."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import uuid

from app.core.enums import AuditActorType, UserRole
from app.db.session import SessionFactory, engine
from app.db.tenancy import platform_scope
from app.modules.audit.service import record
from app.modules.auth.service import create_user


async def _create_reviewer(bank_id: uuid.UUID, email: str, password: str) -> uuid.UUID:
    async with SessionFactory() as session:
        with platform_scope():
            user = await create_user(
                session,
                email=email,
                full_name=email,
                password=password,
                role=UserRole.BANK_REVIEWER,
                bank_id=bank_id,
            )
            await record(
                session,
                action="user_created",
                target_type="user",
                target_id=user.id,
                bank_id=bank_id,
                actor_type=AuditActorType.SYSTEM,
                metadata={"role": UserRole.BANK_REVIEWER.value},
            )
            await session.commit()
            return user.id


def main(argv: list[str] | None = None) -> int:
    """Create a reviewer with a required environment or prompted password."""
    parser = argparse.ArgumentParser(prog="python -m app.modules.auth.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    reviewer = commands.add_parser("create-reviewer")
    reviewer.add_argument("--bank-id", required=True, type=uuid.UUID)
    reviewer.add_argument("--email", required=True)
    args = parser.parse_args(argv)
    password = os.environ.get("REVIEWER_PASSWORD")
    if not password:
        password = getpass.getpass("Reviewer password: ")
        confirmation = getpass.getpass("Confirm reviewer password: ")
        if password != confirmation:
            parser.error("Passwords do not match.")
    if len(password) < 12:
        parser.error("Reviewer password must contain at least 12 characters.")
    user_id = asyncio.run(_create_reviewer(args.bank_id, args.email, password))
    print(f"reviewer_id={user_id} bank_id={args.bank_id}")
    asyncio.run(engine.dispose())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
