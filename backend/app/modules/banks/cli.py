"""Operator CLI for bank provisioning and API-key management.

Full admin REST APIs arrive in the final step, so these operations are
intentionally CLI-only for now. New keys are printed once and never stored in
plaintext.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Sequence

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import SessionFactory, engine
from app.db.tenancy import platform_scope
from app.modules.banks.service import create_api_key, create_bank, revoke_api_key, rotate_api_key


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bank-admin", description="Provision banks and API keys")
    commands = parser.add_subparsers(dest="command", required=True)

    bank = commands.add_parser("create-bank", help="Create a bank and seed its scoring config")
    bank.add_argument("--name", required=True)
    bank.add_argument("--code", required=True)
    bank.add_argument("--allowed-redirect-url", action="append", default=[])
    bank.add_argument("--callback-url")
    bank.add_argument("--default-language", choices=["ar", "en"], default="ar")

    key = commands.add_parser("create-api-key", help="Create a bank API key (shown once)")
    key.add_argument("--bank-id", required=True)
    key.add_argument("--label", default="bank-app")

    revoke = commands.add_parser("revoke-api-key", help="Revoke a bank API key")
    revoke.add_argument("--key-id", required=True)

    rotate = commands.add_parser("rotate-api-key", help="Replace a key and revoke the old one")
    rotate.add_argument("--key-id", required=True)

    return parser


async def _run(args: argparse.Namespace) -> int:
    configure_logging(get_settings())
    async with SessionFactory() as session:
        with platform_scope():
            if args.command == "create-bank":
                bank = await create_bank(
                    session,
                    name=args.name,
                    code=args.code,
                    allowed_redirect_urls=args.allowed_redirect_url,
                    callback_url=args.callback_url,
                    default_language=args.default_language,
                )
                await session.commit()
                print(f"bank_id={bank.id}")
                return 0

            if args.command == "create-api-key":
                _, raw_key = await create_api_key(
                    session, bank_id=uuid.UUID(args.bank_id), label=args.label
                )
                await session.commit()
                print("Save this key now; it will not be shown again:")
                print(raw_key)
                return 0

            if args.command == "revoke-api-key":
                api_key = await revoke_api_key(session, uuid.UUID(args.key_id))
                await session.commit()
                print(f"revoked={api_key.id}")
                return 0

            _, raw_key = await rotate_api_key(session, uuid.UUID(args.key_id))
            await session.commit()
            print("Save this replacement key now; it will not be shown again:")
            print(raw_key)
            return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns a process exit code."""
    args = _parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    finally:
        asyncio.run(engine.dispose())


if __name__ == "__main__":
    sys.exit(main())
