"""AES-256-GCM envelope encryption for stored document bytes.

Each file gets a random 32-byte data key. That key is wrapped with a dedicated,
versioned storage master key, and the wrapped key plus the key version travel
in an authenticated header next to the ciphertext::

    magic | header length | JSON header | file nonce | AES-GCM ciphertext

The header is additional authenticated data for the file ciphertext, so it
cannot be relabelled or modified without breaking decryption. Old files remain
readable after a master-key rotation because their header records the version.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings
from app.core.errors import CryptographyError

_MAGIC = b"EKYCFS1"
_LENGTH_BYTES = 2
_NONCE_BYTES = 12
_DATA_KEY_BYTES = 32
_MAX_HEADER_BYTES = 8192
_WRAP_AAD_PREFIX = b"ekyc-storage-wrap:"
KeyRing = Mapping[str, bytes]


@dataclass(frozen=True)
class EncryptedBlob:
    """Encrypted bytes plus the master-key version used for the data key."""

    data: bytes
    key_version: str


@dataclass(frozen=True)
class DecryptedBlob:
    """Plaintext and the master-key version recovered from the file header."""

    data: bytes
    key_version: str


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def configured_storage_key_ring() -> dict[str, bytes]:
    """Derive 32-byte master keys from the configured secrets, by version."""
    return {
        version: hashlib.sha256(secret.encode("utf-8")).digest()
        for version, secret in get_settings().storage_master_keys.items()
    }


def configured_active_key_version() -> str:
    """Return the master-key version used for new files."""
    return get_settings().storage_active_key_version


def _require_master_key(ring: KeyRing, version: str) -> bytes:
    try:
        return ring[version]
    except KeyError as exc:
        raise CryptographyError(f"Unknown storage master key version: {version}.") from exc


def _wrap_aad(version: str) -> bytes:
    return _WRAP_AAD_PREFIX + version.encode("utf-8")


def encrypt_bytes(
    plaintext: bytes,
    *,
    version: str | None = None,
    key_ring: KeyRing | None = None,
) -> EncryptedBlob:
    """Encrypt bytes with a fresh data key wrapped by a versioned master key."""
    ring = configured_storage_key_ring() if key_ring is None else key_ring
    key_version = version or configured_active_key_version()
    master_key = _require_master_key(ring, key_version)

    data_key = os.urandom(_DATA_KEY_BYTES)
    wrap_nonce = os.urandom(_NONCE_BYTES)
    wrapped_key = AESGCM(master_key).encrypt(wrap_nonce, data_key, _wrap_aad(key_version))
    header: dict[str, Any] = {
        "algorithm": "AES-256-GCM",
        "format": 1,
        "key_version": key_version,
        "wrapped_data_key": _b64encode(wrap_nonce + wrapped_key),
        "data_nonce": _b64encode(os.urandom(_NONCE_BYTES)),
    }
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(header_bytes) > _MAX_HEADER_BYTES:
        msg = "Storage encryption header exceeds the supported size."
        raise CryptographyError(msg)
    aad = _MAGIC + struct.pack(">H", len(header_bytes)) + header_bytes

    file_nonce = _b64decode(header["data_nonce"])
    ciphertext = AESGCM(data_key).encrypt(file_nonce, plaintext, aad)
    return EncryptedBlob(data=aad + file_nonce + ciphertext, key_version=key_version)


def key_version_of(blob: bytes) -> str:
    """Read the master-key version recorded in an encrypted file header."""
    try:
        header = _parse_header(blob)
        version = header["key_version"]
        if not isinstance(version, str):
            raise ValueError("key_version is not a string")
        return version
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise CryptographyError("Stored file has an invalid encryption header.") from exc


def _parse_header(blob: bytes) -> dict[str, Any]:
    if len(blob) < len(_MAGIC) + _LENGTH_BYTES or not blob.startswith(_MAGIC):
        raise ValueError("unknown storage file format")
    offset = len(_MAGIC)
    (length,) = struct.unpack_from(">H", blob, offset)
    offset += _LENGTH_BYTES
    end = offset + length
    if length == 0 or end + _NONCE_BYTES > len(blob) or length > _MAX_HEADER_BYTES:
        raise ValueError("invalid storage header length")
    header = json.loads(blob[offset:end].decode("utf-8"))
    if not isinstance(header, dict) or header.get("format") != 1:
        raise ValueError("unsupported storage header")
    return header


def decrypt_bytes(
    blob: bytes,
    *,
    expected_version: str | None = None,
    key_ring: KeyRing | None = None,
) -> DecryptedBlob:
    """Decrypt an envelope with the key version recorded inside it."""
    ring = configured_storage_key_ring() if key_ring is None else key_ring
    try:
        header = _parse_header(blob)
        version = header["key_version"]
        if not isinstance(version, str):
            raise ValueError("key_version is not a string")
        if expected_version is not None and version != expected_version:
            raise ValueError("stored key version does not match document metadata")
        master_key = _require_master_key(ring, version)
        wrapped = _b64decode(header["wrapped_data_key"])
        wrap_nonce, wrapped_key = wrapped[:_NONCE_BYTES], wrapped[_NONCE_BYTES:]
        if len(wrap_nonce) != _NONCE_BYTES or not wrapped_key:
            raise ValueError("invalid wrapped data key")
        data_key = AESGCM(master_key).decrypt(wrap_nonce, wrapped_key, _wrap_aad(version))

        (header_length,) = struct.unpack_from(">H", blob, len(_MAGIC))
        offset = len(_MAGIC) + _LENGTH_BYTES + header_length
        aad = blob[:offset]
        file_nonce = _b64decode(header["data_nonce"])
        if len(file_nonce) != _NONCE_BYTES:
            raise ValueError("invalid file nonce")
        ciphertext = blob[offset + _NONCE_BYTES :]
        plaintext = AESGCM(data_key).decrypt(file_nonce, ciphertext, aad)
        return DecryptedBlob(data=plaintext, key_version=version)
    except (ValueError, KeyError, TypeError, InvalidTag, binascii.Error, UnicodeDecodeError) as exc:
        raise CryptographyError("Stored file could not be decrypted.") from exc
