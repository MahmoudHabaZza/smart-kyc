from __future__ import annotations

import argparse
import asyncio
import json

from app.db import models as _models  # noqa: F401
from app.db.session import SessionFactory, engine
from app.modules.audit.service import drain_outbox


async def _drain() -> int:
    total = 0
    while True:
        drained = await drain_outbox(SessionFactory)
        total += drained
        if drained == 0:
            break
    await engine.dispose()
    return total


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.modules.audit.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("drain")
    parser.parse_args()
    print(json.dumps({"drained": asyncio.run(_drain())}, sort_keys=True))


if __name__ == "__main__":
    main()
