"""add encrypted document uploads

Revision ID: c7f3a9b12e64
Revises: b9e4a1c7d2f8
Create Date: 2026-11-23 12:00:00.000000

Step 5 extends ``documents`` with encrypted-file metadata, versioning and a
status lifecycle, and adds the in-progress ID-verification case status.
PostgreSQL cannot remove enum values on downgrade, so the two added values and
the ``document_status`` type intentionally survive a downgrade; only columns
and indexes are reversed.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7f3a9b12e64"
down_revision: str | None = "b9e4a1c7d2f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add Step 5 document and case-status schema."""
    op.execute("ALTER TYPE case_status ADD VALUE IF NOT EXISTS 'id_verification_in_progress'")
    op.execute("ALTER TYPE document_kind ADD VALUE IF NOT EXISTS 'id_front'")
    op.execute("CREATE TYPE document_status AS ENUM ('active', 'superseded', 'deleted')")

    op.add_column(
        "documents",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.alter_column("documents", "version", server_default=None)
    op.add_column(
        "documents",
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.alter_column("documents", "attempt_number", server_default=None)
    op.add_column(
        "documents",
        sa.Column(
            "key_version", sa.String(length=64), nullable=False, server_default=sa.text("'v1'")
        ),
    )
    op.alter_column("documents", "key_version", server_default=None)
    op.add_column(
        "documents",
        sa.Column("width", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("documents", "width", server_default=None)
    op.add_column(
        "documents",
        sa.Column("height", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("documents", "height", server_default=None)
    op.add_column(
        "documents",
        sa.Column(
            "status",
            sa.Enum("active", "superseded", "deleted", name="document_status", create_type=False),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
    )
    op.alter_column("documents", "status", server_default=None)
    op.add_column("documents", sa.Column("delete_after", sa.DateTime(timezone=True), nullable=True))

    op.create_check_constraint("ck_document_version_positive", "documents", "version > 0")
    op.create_check_constraint("ck_document_attempt_positive", "documents", "attempt_number > 0")
    op.create_index(op.f("ix_documents_checksum_sha256"), "documents", ["checksum_sha256"])
    op.create_index(
        "ix_documents_bank_checksum", "documents", ["bank_id", "checksum_sha256"], unique=False
    )
    op.create_index(op.f("ix_documents_status"), "documents", ["status"], unique=False)


def downgrade() -> None:
    """Reverse the Step 5 schema (enum values cannot be removed safely)."""
    op.drop_index(op.f("ix_documents_status"), table_name="documents")
    op.drop_index("ix_documents_bank_checksum", table_name="documents")
    op.drop_index(op.f("ix_documents_checksum_sha256"), table_name="documents")
    op.drop_constraint("ck_document_attempt_positive", "documents", type_="check")
    op.drop_constraint("ck_document_version_positive", "documents", type_="check")

    op.drop_column("documents", "delete_after")
    op.drop_column("documents", "status")
    op.drop_column("documents", "height")
    op.drop_column("documents", "width")
    op.drop_column("documents", "key_version")
    op.drop_column("documents", "attempt_number")
    op.drop_column("documents", "version")

    op.execute("DROP TYPE document_status")
