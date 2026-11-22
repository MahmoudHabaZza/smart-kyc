"""Encrypted SQLAlchemy column types for PII at rest."""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import Dialect
from sqlalchemy.types import Text, TypeDecorator

from app.core.crypto import decrypt as decrypt_text
from app.core.crypto import decrypt_json, encrypt_json
from app.core.crypto import encrypt as encrypt_text


class EncryptedString(TypeDecorator[str]):
    """Stores a string as an AES-GCM envelope; decrypts transparently on read."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        return encrypt_text(str(value))

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        return decrypt_text(str(value))


class EncryptedJSON(TypeDecorator[Any]):
    """Stores arbitrary JSON as an AES-GCM envelope."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        return encrypt_json(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        return decrypt_json(str(value))
