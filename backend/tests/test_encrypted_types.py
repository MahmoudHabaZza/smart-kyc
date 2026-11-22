"""Encrypted column types must store ciphertext and decrypt on read."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import String, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedJSON, EncryptedString


class PIIProbe(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Test-only table proving the TypeDecorators work through SQLAlchemy."""

    __tablename__ = "pii_probe"

    name: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON, nullable=False)
    note: Mapped[str] = mapped_column(String(50), nullable=False)


async def test_pii_columns_are_encrypted_at_rest(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    probe_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            PIIProbe(
                id=probe_id,
                name="Ahmed Ali",
                payload={"full_name": "Ahmed Ali", "national_id": "12345678901234"},
                note="plaintext control",
            )
        )
        await session.commit()

    async with session_factory() as session:
        row = (
            await session.execute(
                text("SELECT name, payload FROM pii_probe WHERE id = :id"), {"id": probe_id.hex}
            )
        ).one()
        assert "Ahmed Ali" not in row[0]
        assert "12345678901234" not in row[1]
        assert row[0].startswith("enc:v1:")

    async with session_factory() as session:
        loaded = await session.get(PIIProbe, probe_id)
        assert loaded is not None
        assert loaded.name == "Ahmed Ali"
        assert loaded.payload["national_id"] == "12345678901234"
        assert loaded.note == "plaintext control"
