"""Export the platform OpenAPI schema.

Run inside the Compose API service (where the required secrets are already in
the environment)::

    docker compose exec -T api python scripts/export_openapi.py --output /app/docs/openapi.json

``--stdout`` is also available for piping the schema to another process. The
checked-in ``backend/docs/openapi.json`` is generated output, not a hand-edited
contract; the authoritative signed-delivery contract is
``docs/bank-integration.md``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.main import app


def _schema() -> dict[str, Any]:
    """Return the FastAPI schema with stable key ordering and two-space indent."""
    return app.openapi()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", type=Path, help="Write the schema to this file.")
    target.add_argument("--stdout", action="store_true", help="Print the schema as JSON.")
    args = parser.parse_args()

    payload = json.dumps(_schema(), indent=2, sort_keys=True) + "\n"
    if args.stdout:
        sys.stdout.write(payload)
        return
    assert args.output is not None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload, encoding="utf-8")
    sys.stdout.write(f"Wrote OpenAPI schema to {args.output}\n")


if __name__ == "__main__":
    main()
