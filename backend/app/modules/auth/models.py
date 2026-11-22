"""User accounts for platform admins, bank reviewers and auditors."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import UserRole, enum_db_values
from app.db.base import Base, PlatformManaged, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedString


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """Platform-level identity; ``bank_id`` is set only for bank reviewers."""

    __tablename__ = "users"

    bank_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("banks.id", ondelete="CASCADE"), nullable=True, index=True
    )
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole, values_callable=enum_db_values, name="user_role"),
        nullable=False,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
