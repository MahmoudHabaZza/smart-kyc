"""Codec and validation helpers for the Ed25519 signing key ring.

Keys arrive as base64url-encoded raw 32-byte private keys. No usable key is
hard-coded anywhere: the application only accepts a complete ring supplied by
the deployer (or by the test fixtures).
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

_KID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PRIVATE_KEY_BYTES = 32


class SigningKeyError(ValueError):
    """Raised when a configured signing key is malformed."""


def validate_kid(kid: str) -> str:
    """Require a short, URL-safe key identifier."""
    if not isinstance(kid, str) or _KID_PATTERN.fullmatch(kid) is None:
        msg = "Signing key ids must be 1-64 characters of [A-Za-z0-9_-]."
        raise SigningKeyError(msg)
    return kid


def decode_private_key(value: str) -> Ed25519PrivateKey:
    """Decode one base64url private key and reject non-canonical encodings."""
    if not isinstance(value, str) or not value:
        msg = "SIGNING_KEYS values must be non-empty base64url strings."
        raise SigningKeyError(msg)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError) as exc:
        msg = "SIGNING_KEYS values must be valid base64url."
        raise SigningKeyError(msg) from exc
    if len(raw) != _PRIVATE_KEY_BYTES:
        msg = "Ed25519 private keys must decode to exactly 32 raw bytes."
        raise SigningKeyError(msg)
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != value:
        msg = "SIGNING_KEYS values must use unpadded base64url encoding."
        raise SigningKeyError(msg)
    if not any(raw):
        msg = "All-zero Ed25519 private keys are not accepted."
        raise SigningKeyError(msg)
    return Ed25519PrivateKey.from_private_bytes(raw)


def decode_public_key(value: str) -> Ed25519PublicKey:
    """Decode one base64url-encoded Ed25519 public key for verification."""
    if not isinstance(value, str) or not value:
        msg = "Public keys must be non-empty base64url strings."
        raise SigningKeyError(msg)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError) as exc:
        msg = "Public keys must be valid base64url."
        raise SigningKeyError(msg) from exc
    if len(raw) != _PRIVATE_KEY_BYTES:
        msg = "Ed25519 public keys must decode to exactly 32 bytes."
        raise SigningKeyError(msg)
    return Ed25519PublicKey.from_public_bytes(raw)


def b64url(data: bytes) -> str:
    """Encode bytes as unpadded base64url (JWK and signature representation)."""
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def validate_key_ring(signing_keys: Mapping[str, str], active_kid: str, *, required: bool) -> None:
    """Validate the whole ring at startup, before any process accepts work."""
    if required and (not signing_keys or not active_kid):
        msg = "SIGNING_KEYS and SIGNING_ACTIVE_KID are required outside development."
        raise SigningKeyError(msg)
    for kid, value in signing_keys.items():
        validate_kid(kid)
        decode_private_key(value)
    if signing_keys:
        validate_kid(active_kid)
        if active_kid not in signing_keys:
            msg = "SIGNING_ACTIVE_KID is missing from SIGNING_KEYS."
            raise SigningKeyError(msg)
