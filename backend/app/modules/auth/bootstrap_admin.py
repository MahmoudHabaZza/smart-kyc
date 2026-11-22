"""CLI: bootstrap the first platform admin (password comes from the environment).

    BOOTSTRAP_ADMIN_PASSWORD='...' python -m app.modules.auth.bootstrap_admin \
        --email admin@example.com --full-name "Platform Admin"
"""

from __future__ import annotations

import argparse
import asyncio
import os

from app.db.session import SessionFactory, engine
from app.modules.auth.service import bootstrap_admin


async def _run(email: str, full_name: str, password: str) -> None:
    async with SessionFactory() as session:
        user = await bootstrap_admin(session, email=email, full_name=full_name, password=password)
        await session.commit()
        print(f"Created platform admin {user.id} ({user.email}).")
    await engine.dispose()


def main() -> None:
    """Entry point with no default password anywhere in code."""
    parser = argparse.ArgumentParser(description="Create the first platform admin")
    parser.add_argument("--email", required=True)
    parser.add_argument("--full-name", required=True)
    args = parser.parse_args()

    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD")
    if not password:
        parser.error("Set BOOTSTRAP_ADMIN_PASSWORD in the environment before running this command.")

    asyncio.run(_run(args.email, args.full_name, password))


if __name__ == "__main__":
    main()
