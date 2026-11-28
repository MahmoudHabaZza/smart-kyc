"""Independent SQLite storage for the mock bank receiver.

The schema is created idempotently by ``scripts/setup_mock_bank.py`` and again
by the service on first use, so a fresh Compose volume needs no manual step.
Only PII-free signed payloads and delivery metadata are stored here.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    client_reference TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    failures_remaining INTEGER NOT NULL DEFAULT 0
        CHECK (failures_remaining >= 0),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS webhook_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id TEXT NOT NULL,
    client_reference TEXT NOT NULL,
    status_code INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS webhook_attempts_delivery_idx
    ON webhook_attempts (delivery_id, id);
CREATE TABLE IF NOT EXISTS decisions (
    delivery_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL,
    session_id TEXT NOT NULL UNIQUE,
    client_reference TEXT NOT NULL,
    outcome TEXT NOT NULL,
    kid TEXT NOT NULL,
    signature TEXT NOT NULL,
    canonical_json TEXT NOT NULL,
    received_at TEXT NOT NULL,
    delivery_attempts INTEGER NOT NULL CHECK (delivery_attempts > 0)
);
CREATE INDEX IF NOT EXISTS decisions_client_reference_idx
    ON decisions (client_reference);
"""


class DecisionConflictError(Exception):
    """Raised when a delivery id or session is reused with different content."""


def iso_utc_now() -> str:
    """Return a microsecond UTC timestamp ending in ``Z``."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class ApplicationRecord:
    """One registered mock bank application and its failure-injection state."""

    client_reference: str
    application_id: str
    failures_remaining: int
    attempts: int
    created_at: str

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-safe representation."""
        return {
            "client_reference": self.client_reference,
            "application_id": self.application_id,
            "failures_remaining": self.failures_remaining,
            "attempts": self.attempts,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class DecisionRecord:
    """A signature-verified decision accepted by the mock bank."""

    delivery_id: str
    decision_id: str
    session_id: str
    client_reference: str
    outcome: str
    kid: str
    signature: str
    canonical_json: str
    received_at: str
    delivery_attempts: int

    def as_dict(self, *, include_payload: bool = False) -> dict[str, Any]:
        """Return a JSON-safe representation; the payload is PII-free."""
        result: dict[str, Any] = {
            "delivery_id": self.delivery_id,
            "decision_id": self.decision_id,
            "session_id": self.session_id,
            "client_reference": self.client_reference,
            "outcome": self.outcome,
            "kid": self.kid,
            "signature": self.signature,
            "signature_verified": True,
            "received_at": self.received_at,
            "delivery_attempts": self.delivery_attempts,
        }
        if include_payload:
            result["payload"] = json.loads(self.canonical_json)
            result["canonical_json"] = self.canonical_json
        return result


class MockBankStore:
    """Small synchronous store; each method owns one short SQLite transaction."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def initialize(self) -> None:
        """Create the parent directory and every table; safe to repeat."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as connection:
            connection.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit on success, roll back on error, and always close the handle."""
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def register_application(
        self, *, client_reference: str, failures_remaining: int
    ) -> ApplicationRecord:
        """Register or re-arm one application, preserving its attempt count."""
        with self._transaction() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM applications WHERE client_reference = ?", (client_reference,)
            ).fetchone()
            if existing is None:
                application_id = str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"mock-bank:{client_reference}")
                )
                connection.execute(
                    "INSERT INTO applications "
                    "(client_reference, application_id, failures_remaining, attempts, created_at) "
                    "VALUES (?, ?, ?, 0, ?)",
                    (client_reference, application_id, failures_remaining, iso_utc_now()),
                )
            else:
                application_id = str(existing["application_id"])
                connection.execute(
                    "UPDATE applications SET failures_remaining = ? WHERE client_reference = ?",
                    (failures_remaining, client_reference),
                )
            row = connection.execute(
                "SELECT * FROM applications WHERE client_reference = ?", (client_reference,)
            ).fetchone()
        assert row is not None
        return ApplicationRecord(
            client_reference=str(row["client_reference"]),
            application_id=application_id,
            failures_remaining=int(row["failures_remaining"]),
            attempts=int(row["attempts"]),
            created_at=str(row["created_at"]),
        )

    def get_application(self, client_reference: str) -> ApplicationRecord | None:
        """Look up an application by its opaque client reference."""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM applications WHERE client_reference = ?", (client_reference,)
            ).fetchone()
        if row is None:
            return None
        return ApplicationRecord(
            client_reference=str(row["client_reference"]),
            application_id=str(row["application_id"]),
            failures_remaining=int(row["failures_remaining"]),
            attempts=int(row["attempts"]),
            created_at=str(row["created_at"]),
        )

    def claim_attempt(self, *, client_reference: str, delivery_id: str) -> tuple[bool, int]:
        """Count one webhook attempt and consume one injected failure if armed.

        Returns ``(injected, attempts)``. The attempt row starts as ``pending``
        unless injection applies; the request handler calls ``complete_attempt``
        once the outcome is known.
        """
        with self._transaction() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM applications WHERE client_reference = ?", (client_reference,)
            ).fetchone()
            if row is None:
                return False, 0
            attempts = int(row["attempts"]) + 1
            injected = int(row["failures_remaining"]) > 0
            connection.execute(
                "UPDATE applications SET attempts = ?, failures_remaining = ? "
                "WHERE client_reference = ?",
                (
                    attempts,
                    max(0, int(row["failures_remaining"]) - int(injected)),
                    client_reference,
                ),
            )
            connection.execute(
                "INSERT INTO webhook_attempts "
                "(delivery_id, client_reference, status_code, detail, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    delivery_id,
                    client_reference,
                    503 if injected else 0,
                    "injected_failure" if injected else "pending",
                    iso_utc_now(),
                ),
            )
        return injected, attempts

    def complete_attempt(self, *, delivery_id: str, status_code: int, detail: str) -> None:
        """Fill in the outcome of the most recent attempt for a delivery id."""
        with self._transaction() as connection:
            connection.execute(
                "UPDATE webhook_attempts SET status_code = ?, detail = ? "
                "WHERE id = (SELECT id FROM webhook_attempts WHERE delivery_id = ? "
                "ORDER BY id DESC LIMIT 1)",
                (status_code, detail, delivery_id),
            )

    def store_decision(
        self,
        *,
        delivery_id: str,
        decision_id: str,
        session_id: str,
        client_reference: str,
        outcome: str,
        kid: str,
        signature: str,
        canonical_json: str,
        delivery_attempts: int,
    ) -> tuple[DecisionRecord, bool]:
        """Insert one verified decision; return ``(record, duplicate)``."""
        with self._transaction() as connection:
            connection.execute("BEGIN IMMEDIATE")
            same_delivery = connection.execute(
                "SELECT * FROM decisions WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
            if same_delivery is not None:
                if (
                    str(same_delivery["canonical_json"]) != canonical_json
                    or str(same_delivery["signature"]) != signature
                ):
                    msg = "Delivery id reused with different signed content."
                    raise DecisionConflictError(msg)
                return self._record(cast("sqlite3.Row", same_delivery)), True
            same_session = connection.execute(
                "SELECT * FROM decisions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if same_session is not None:
                if str(same_session["delivery_id"]) != delivery_id:
                    msg = "Session already has a different delivery."
                    raise DecisionConflictError(msg)
                return self._record(cast("sqlite3.Row", same_session)), True
            connection.execute(
                "INSERT INTO decisions "
                "(delivery_id, decision_id, session_id, client_reference, outcome, kid, "
                "signature, canonical_json, received_at, delivery_attempts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    delivery_id,
                    decision_id,
                    session_id,
                    client_reference,
                    outcome,
                    kid,
                    signature,
                    canonical_json,
                    iso_utc_now(),
                    delivery_attempts,
                ),
            )
            row = connection.execute(
                "SELECT * FROM decisions WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
        assert row is not None
        return self._record(cast("sqlite3.Row", row)), False

    @staticmethod
    def _record(row: sqlite3.Row) -> DecisionRecord:
        return DecisionRecord(
            delivery_id=str(row["delivery_id"]),
            decision_id=str(row["decision_id"]),
            session_id=str(row["session_id"]),
            client_reference=str(row["client_reference"]),
            outcome=str(row["outcome"]),
            kid=str(row["kid"]),
            signature=str(row["signature"]),
            canonical_json=str(row["canonical_json"]),
            received_at=str(row["received_at"]),
            delivery_attempts=int(row["delivery_attempts"]),
        )

    def get_decision(self, session_id: str) -> DecisionRecord | None:
        """Return the accepted decision for one verification session."""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM decisions WHERE session_id = ?", (session_id,)
            ).fetchone()
        return None if row is None else self._record(cast("sqlite3.Row", row))

    def list_decisions(self) -> list[DecisionRecord]:
        """Return accepted decisions newest first."""
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM decisions ORDER BY received_at DESC"
            ).fetchall()
        return [self._record(cast("sqlite3.Row", row)) for row in rows]

    def attempt_count(self, delivery_id: str) -> int:
        """Return the number of webhook attempts recorded for one delivery."""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM webhook_attempts WHERE delivery_id = ?",
                (delivery_id,),
            ).fetchone()
        return 0 if row is None else int(row["total"])

    def counts(self) -> dict[str, int]:
        """Return table counts for the health endpoint."""
        with self._transaction() as connection:
            applications = connection.execute(
                "SELECT COUNT(*) AS total FROM applications"
            ).fetchone()
            decisions = connection.execute("SELECT COUNT(*) AS total FROM decisions").fetchone()
            attempts = connection.execute(
                "SELECT COUNT(*) AS total FROM webhook_attempts"
            ).fetchone()
        return {
            "applications": 0 if applications is None else int(applications["total"]),
            "decisions": 0 if decisions is None else int(decisions["total"]),
            "webhook_attempts": 0 if attempts is None else int(attempts["total"]),
        }
