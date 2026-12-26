from __future__ import annotations

import json
from pathlib import Path

from mock_bank.app import app


def main() -> None:
    destination = Path(__file__).resolve().parents[1] / "mock_bank" / "openapi.json"
    destination.write_text(
        json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"Wrote mock-bank OpenAPI schema: {destination.relative_to(destination.parents[1])}")


if __name__ == "__main__":
    main()
