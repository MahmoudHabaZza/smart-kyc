"""fix signed decision immutability trigger on PostgreSQL

Revision ID: e2b8c4f6a1d9
Revises: c1f4a7b92e63
Create Date: 2026-11-28 21:10:00.000000

``decisions.reason_codes`` and ``decisions.breakdown`` use the generic ``json``
type, which has no equality operator in PostgreSQL. Comparing them with
``IS DISTINCT FROM`` in the signed-decision immutability trigger therefore made
every update of a signed row fail. Cast the JSON values to ``jsonb`` for the
comparison so legitimate metadata updates (session id, retry bookkeeping) still
succeed while the signed fields remain immutable.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "e2b8c4f6a1d9"
down_revision: str | None = "c1f4a7b92e63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FUNCTION = "fn_reject_signed_decision_mutation"
_TRIGGER = "trg_decisions_signed_immutable"

_FIXED_FUNCTION = f"""
CREATE OR REPLACE FUNCTION {_FUNCTION}() RETURNS trigger AS $$
BEGIN
    IF OLD.signature IS NOT NULL AND (
        OLD.decision IS DISTINCT FROM NEW.decision
        OR OLD.case_id IS DISTINCT FROM NEW.case_id
        OR OLD.session_id IS DISTINCT FROM NEW.session_id
        OR OLD.reason_codes::jsonb IS DISTINCT FROM NEW.reason_codes::jsonb
        OR OLD.breakdown::jsonb IS DISTINCT FROM NEW.breakdown::jsonb
        OR OLD.payload IS DISTINCT FROM NEW.payload
        OR OLD.nonce IS DISTINCT FROM NEW.nonce
        OR OLD.signature IS DISTINCT FROM NEW.signature
        OR OLD.signing_kid IS DISTINCT FROM NEW.signing_kid
        OR OLD.signature_algorithm IS DISTINCT FROM NEW.signature_algorithm
        OR OLD.signed_at IS DISTINCT FROM NEW.signed_at
        OR OLD.bank_id IS DISTINCT FROM NEW.bank_id
    ) THEN
        RAISE EXCEPTION 'signed decisions are immutable';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql
"""

_ORIGINAL_FUNCTION = f"""
CREATE OR REPLACE FUNCTION {_FUNCTION}() RETURNS trigger AS $$
BEGIN
    IF OLD.signature IS NOT NULL AND (
        OLD.decision IS DISTINCT FROM NEW.decision
        OR OLD.case_id IS DISTINCT FROM NEW.case_id
        OR OLD.session_id IS DISTINCT FROM NEW.session_id
        OR OLD.reason_codes IS DISTINCT FROM NEW.reason_codes
        OR OLD.breakdown IS DISTINCT FROM NEW.breakdown
        OR OLD.payload IS DISTINCT FROM NEW.payload
        OR OLD.nonce IS DISTINCT FROM NEW.nonce
        OR OLD.signature IS DISTINCT FROM NEW.signature
        OR OLD.signing_kid IS DISTINCT FROM NEW.signing_kid
        OR OLD.signature_algorithm IS DISTINCT FROM NEW.signature_algorithm
        OR OLD.signed_at IS DISTINCT FROM NEW.signed_at
        OR OLD.bank_id IS DISTINCT FROM NEW.bank_id
    ) THEN
        RAISE EXCEPTION 'signed decisions are immutable';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    """Replace the trigger function with one that can compare JSON columns."""
    # The trigger itself is unchanged; CREATE OR REPLACE FUNCTION keeps it bound.
    op.execute(_FIXED_FUNCTION)


def downgrade() -> None:
    """Restore the original (PostgreSQL-incompatible) trigger function."""
    op.execute(f"DROP TRIGGER IF EXISTS {_TRIGGER} ON decisions")
    op.execute(f"DROP FUNCTION IF EXISTS {_FUNCTION}()")
    op.execute(_ORIGINAL_FUNCTION)
    op.execute(
        f"""
        CREATE TRIGGER {_TRIGGER}
        BEFORE UPDATE ON decisions
        FOR EACH ROW EXECUTE FUNCTION {_FUNCTION}()
        """
    )
