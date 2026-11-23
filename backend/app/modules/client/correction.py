"""Encrypted history of applicant corrections to personal information."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped
from app.db.types import EncryptedJSON


class PersonalInfoCorrection(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """One validated correction, with both snapshots encrypted at rest.

    ``changed_fields`` contains only stable field names so the client can show
    what changed without exposing OCR values or PII in audit metadata.
    """

    __tablename__ = "personal_info_corrections"
    __table_args__ = (
        UniqueConstraint("case_id", "version", name="uq_personal_info_correction_version"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    changed_fields: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    previous_values: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON, nullable=False)
    corrected_values: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON, nullable=False)
