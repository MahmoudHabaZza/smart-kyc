"""SQLite trigger used by tests to enforce signed-decision immutability.

PostgreSQL equivalent lives in the Step 11A Alembic migration. Delivery and
retry bookkeeping remain mutable; the signed payload and its inputs do not.
"""

from __future__ import annotations

SQLITE_SIGNED_DECISION_TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS trg_decisions_signed_immutable
       BEFORE UPDATE ON decisions
       WHEN OLD.signature IS NOT NULL AND (
           OLD.decision IS NOT NEW.decision
           OR OLD.case_id IS NOT NEW.case_id
           OR OLD.session_id IS NOT NEW.session_id
           OR OLD.reason_codes IS NOT NEW.reason_codes
           OR OLD.breakdown IS NOT NEW.breakdown
           OR OLD.payload IS NOT NEW.payload
           OR OLD.nonce IS NOT NEW.nonce
           OR OLD.signature IS NOT NEW.signature
           OR OLD.signing_kid IS NOT NEW.signing_kid
           OR OLD.signature_algorithm IS NOT NEW.signature_algorithm
           OR OLD.signed_at IS NOT NEW.signed_at
           OR OLD.bank_id IS NOT NEW.bank_id
       )
       BEGIN
           SELECT RAISE(ABORT, 'signed decisions are immutable');
       END""",
)
