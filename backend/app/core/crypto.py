"""PII encryption and keyed blind indexes.

Ciphertext format (stored in a TEXT column)::

    enc:<version>:<base64url(nonce || aes-gcm-ciphertext)>

The version is authenticated as additional data, so a payload cannot be
relabelled with a different key version. Keys are derived with SHA-256 from
the configured secrets; the active version is used for writes and the
embedded version selects the key for reads, enabling zero-downtime rotation.
Blind indexes (including the national ID) use BLIND_INDEX_KEY, an independent
HMAC key; no separate national-ID key setting exists.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import unicodedata
from functools import lru_cache
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings
from app.core.errors import CryptographyError

_NONCE_BYTES = 12
_ENVELOPE_PREFIX = "enc"


@lru_cache(maxsize=1)
def _key_ring() -> dict[str, bytes]:
    """Derive one 32-byte AES key per configured version."""
    return {
        version: hashlib.sha256(secret.encode("utf-8")).digest()
        for version, secret in get_settings().encryption_keys.items()
    }


@lru_cache(maxsize=1)
def _blind_index_key() -> bytes:
    """Derive BLIND_INDEX_KEY, the national-ID HMAC key used for blind indexes."""
    return hashlib.sha256(get_settings().blind_index_key.encode("utf-8")).digest()


def encrypt(plaintext: str, *, version: str | None = None) -> str:
    """Encrypt a string with ``version`` (the active version by default).

    Passing an explicit version exists for key-rotation tests and migration
    tooling; normal application code should use the active version.
    """
    version = version or get_settings().encryption_active_key_version
    nonce = os.urandom(_NONCE_BYTES)
    try:
        key = _key_ring()[version]
    except KeyError as exc:
        raise CryptographyError(f"Unknown encryption key version: {version}.") from exc
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), version.encode("ascii"))
    payload = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_ENVELOPE_PREFIX}:{version}:{payload}"


def decrypt(token: str) -> str:
    """Decrypt an envelope with the key version recorded inside it."""
    try:
        prefix, version, payload = token.split(":", 2)
        if prefix != _ENVELOPE_PREFIX:
            raise ValueError("unknown envelope prefix")
        raw = base64.urlsafe_b64decode(payload)
        nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
        return (
            AESGCM(_key_ring()[version])
            .decrypt(nonce, ciphertext, version.encode("ascii"))
            .decode("utf-8")
        )
    except (ValueError, KeyError, InvalidTag, UnicodeDecodeError) as exc:
        raise CryptographyError(
            "Stored value could not be decrypted with the configured keys."
        ) from exc


def encrypt_json(value: Any) -> str:
    """Serialise JSON and encrypt it (used by ``EncryptedJSON``)."""
    return encrypt(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str))


def decrypt_json(token: str) -> Any:
    """Decrypt and deserialise a JSON envelope."""
    return json.loads(decrypt(token))


def _normalise_lookup_value(value: str) -> str:
    """Normalise text for blind indexes: Unicode NFKC, ASCII digits, lowercase."""
    normalised = unicodedata.normalize("NFKC", value).strip().lower()
    # NFKC does not convert all decimal digit scripts (notably Arabic-Indic),
    # so map every decimal digit explicitly to its ASCII equivalent.
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char for char in normalised
    )


def blind_index(value: str) -> str:
    """Return a deterministic keyed HMAC for equality lookups.

    Normalisation means localised digit input (e.g. Arabic-Indic numerals)
    produces the same index as the equivalent ASCII input.
    """
    normalised = _normalise_lookup_value(value)
    return hmac.new(_blind_index_key(), normalised.encode("utf-8"), hashlib.sha256).hexdigest()
