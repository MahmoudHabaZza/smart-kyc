"""Ed25519 signing and verification helpers."""

from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.core.config import get_settings
from app.modules.signing.keycodec import SigningKeyError, b64url
from app.modules.signing.keys import get_key_ring

SIGNATURE_ALGORITHM = "Ed25519"


def sign_canonical_payload(payload: bytes) -> tuple[str, bytes]:
    """Sign one canonical byte string with the active key only."""
    key_ring = get_key_ring()
    key = key_ring.active
    return key.kid, key.private_key.sign(payload)


def encode_signature(signature: bytes) -> str:
    """Encode a raw signature for HTTP headers and the client redirect."""
    return b64url(signature)


def verify_signature(payload: bytes, signature_b64url: str, kid: str) -> bool:
    """Verify a signature against the listed public key for its kid."""
    try:
        public_key: Ed25519PublicKey = get_key_ring().get(kid).public_key
    except SigningKeyError:
        return False
    try:
        signature = b64url_decode(signature_b64url)
    except SigningKeyError:
        return False
    try:
        public_key.verify(signature, payload)
    except (InvalidSignature, ValueError):
        return False
    return True


def b64url_decode(value: str) -> bytes:
    """Decode unpadded base64url (used for signatures and public-key tests)."""
    import base64
    import binascii

    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError) as exc:
        msg = "Invalid base64url value."
        raise SigningKeyError(msg) from exc


def ttl_seconds() -> int:
    """Return the configured canonical-payload replay window."""
    return get_settings().decision_ttl_seconds
