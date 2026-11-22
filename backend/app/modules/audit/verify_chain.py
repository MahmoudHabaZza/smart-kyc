"""CLI: verify the tamper-evident audit chain.

python -m app.modules.audit.verify_chain
"""

from __future__ import annotations

import asyncio
import json
import sys

from app.db.session import SessionFactory, engine
from app.modules.audit.service import verify_chain


async def _run() -> int:
    async with SessionFactory() as session:
        result = await verify_chain(session)
    await engine.dispose()
    print(
        json.dumps(
            {
                "valid": result.valid,
                "entries_checked": result.entries_checked,
                "first_broken_sequence": result.first_broken_sequence,
                "reason": result.reason,
            },
            sort_keys=True,
        )
    )
    return 0 if result.valid else 1


def main() -> int:
    """Return a non-zero exit code when tampering is detected."""
    return asyncio.run(_run())


if __name__ == "__main__":
    sys.exit(main())
