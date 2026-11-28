"""Idempotently create the mock bank's independent SQLite schema.

Usage::

    python -m scripts.setup_mock_bank

The Compose command runs this before Uvicorn so a freshly mounted volume is
usable without any manual database step.
"""

from __future__ import annotations

import json

from mock_bank.settings import MockBankSettings
from mock_bank.store import MockBankStore


def main() -> None:
    """Create the parent directory and all mock bank tables."""
    settings = MockBankSettings.from_env()
    settings.validate()
    store = MockBankStore(settings.db_path)
    store.initialize()
    print(json.dumps({"status": "ready", "db_path": str(settings.db_path)}, sort_keys=True))


if __name__ == "__main__":
    main()
