"""CLI for privacy retention."""

from __future__ import annotations

import argparse
import asyncio
import json

from app.db.session import engine
from app.modules.retention.service import run_retention


async def _run(dry_run: bool) -> dict[str, int]:
    """Run retention and dispose the shared engine on the same event loop."""
    try:
        return await run_retention(dry_run=dry_run)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.modules.retention.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    counts = asyncio.run(_run(dry_run=args.dry_run))
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
