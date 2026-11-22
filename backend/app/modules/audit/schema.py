"""Append-only trigger SQL used by the SQLite test database.

The PostgreSQL equivalents live in the Alembic migration; both block UPDATE
and DELETE on ``audit_logs`` with the same trigger names.
"""

from __future__ import annotations

SQLITE_AUDIT_TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
       BEFORE UPDATE ON audit_logs
       BEGIN
           SELECT RAISE(ABORT, 'audit_logs is append-only');
       END""",
    """CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
       BEFORE DELETE ON audit_logs
       BEGIN
           SELECT RAISE(ABORT, 'audit_logs is append-only');
       END""",
)
