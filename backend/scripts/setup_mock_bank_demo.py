"""Idempotently provision the local headerless mock-bank demo bank and key.

Run inside the ``api`` container (it uses the platform PostgreSQL database)::

    docker compose exec -T api python -m scripts.setup_mock_bank_demo --key-out /tmp/mock_bank_demo_key

The raw API key is written only to ``--key-out`` so a local setup helper can
copy it straight into the git-ignored ``backend/.env``. It is never logged or
printed. A rotation replaces the active demo key and revokes the old one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Sequence
from pathlib import Path

import app.main  # noqa: F401 - register all ORM models and audit listeners
from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import SessionFactory, engine
from app.db.tenancy import platform_scope
from app.modules.banks.models import Bank, BankApiKey
from app.modules.banks.service import create_api_key, create_bank, rotate_api_key

DEFAULT_BANK_CODE = "local-web-demo"
DEFAULT_BANK_NAME = "Local web demo"
DEFAULT_KEY_LABEL = "mock-bank-web-demo"
DEFAULT_RETURN_URL = "http://localhost:3000/return"
DEFAULT_CALLBACK_URL = "http://mock_bank:9000/webhook"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank-code", default=os.getenv("MOCK_BANK_DEMO_BANK_CODE", DEFAULT_BANK_CODE))
    parser.add_argument("--bank-name", default=os.getenv("MOCK_BANK_DEMO_BANK_NAME", DEFAULT_BANK_NAME))
    parser.add_argument("--key-label", default=os.getenv("MOCK_BANK_DEMO_KEY_LABEL", DEFAULT_KEY_LABEL))
    parser.add_argument("--return-url", default=os.getenv("MOCK_BANK_DEMO_RETURN_URL", DEFAULT_RETURN_URL))
    parser.add_argument("--callback-url", default=os.getenv("MOCK_BANK_DEMO_CALLBACK_URL", DEFAULT_CALLBACK_URL))
    parser.add_argument("--key-out", type=Path, required=True)
    return parser


async def _run(args: argparse.Namespace) -> dict[str, object]:
    configure_logging(get_settings())
    async with SessionFactory() as session:
        with platform_scope():
            bank = (
                await session.scalars(select(Bank).where(Bank.code == args.bank_code))
            ).one_or_none()
            if bank is None:
                bank = await create_bank(
                    session,
                    name=args.bank_name,
                    code=args.bank_code,
                    allowed_redirect_urls=[args.return_url],
                    callback_url=args.callback_url,
                )
            else:
                urls = list(bank.allowed_redirect_urls or [])
                if args.return_url not in urls:
                    urls.append(args.return_url)
                bank.allowed_redirect_urls = urls
                bank.callback_url = args.callback_url
                await session.flush()

            active_keys = (
                await session.scalars(
                    select(BankApiKey).where(
                        BankApiKey.bank_id == bank.id,
                        BankApiKey.label == args.key_label,
                        BankApiKey.is_active.is_(True),
                    )
                )
            ).all()
            if active_keys:
                key, raw_key = await rotate_api_key(session, active_keys[0].id)
            else:
                key, raw_key = await create_api_key(session, bank_id=bank.id, label=args.key_label)
            await session.commit()
            return {
                "bank_id": str(bank.id),
                "bank_code": bank.code,
                "allowed_redirect_urls": bank.allowed_redirect_urls,
                "callback_url": bank.callback_url,
                "key_label": key.label,
                "key_prefix": key.key_prefix,
                "raw_key": raw_key,
            }


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        info = asyncio.run(_run(args))
    finally:
        asyncio.run(engine.dispose())

    raw_key = str(info.pop("raw_key"))
    args.key_out.write_text(raw_key, encoding="utf-8")
    os.chmod(args.key_out, 0o600)
    print(json.dumps(info, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
