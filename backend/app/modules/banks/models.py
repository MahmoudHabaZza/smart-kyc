"""Platform-level bank and API-key models (not tenant-scoped)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, PlatformManaged, TimestampMixin, UUIDPrimaryKeyMixin


class Bank(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """A tenant of the platform (a bank)."""

    __tablename__ = "banks"

    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Strict allow-list: only exact URLs from this list may be used as a return_url.
    allowed_redirect_urls: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    callback_url: Mapped[str | None] = mapped_column(String(2048))
    default_language: Mapped[str] = mapped_column(String(8), nullable=False, default="ar")

    api_keys: Mapped[list[BankApiKey]] = relationship(
        back_populates="bank", cascade="all, delete-orphan"
    )


class BankApiKey(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """Hashed API key used by a bank app to create verification sessions."""

    __tablename__ = "bank_api_keys"

    bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("banks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key_prefix: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    bank: Mapped[Bank] = relationship(back_populates="api_keys")
