"""Process-wide Ed25519 key ring and public JWKS publication."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.core.config import Settings, get_settings
from app.modules.signing.keycodec import (
    SigningKeyError,
    b64url,
    decode_private_key,
    validate_kid,
)


@dataclass(frozen=True)
class SigningKey:
    """One decoded private key and its public counterpart."""

    kid: str
    private_key: Ed25519PrivateKey
    public_key: Ed25519PublicKey

    @property
    def public_b64url(self) -> str:
        """Unpadded base64url form of the raw public key."""
        return b64url(self.public_key.public_bytes_raw())


@dataclass(frozen=True)
class KeyRing:
    """All configured keys plus the one key allowed to sign new payloads."""

    keys: dict[str, SigningKey]
    active_kid: str

    @classmethod
    def from_settings(cls, settings: Settings) -> KeyRing:
        """Build and validate a ring from environment-driven settings."""
        keys = {
            validate_kid(kid): SigningKey(
                kid=kid,
                private_key=(private_key := decode_private_key(value)),
                public_key=private_key.public_key(),
            )
            for kid, value in settings.signing_keys.items()
        }
        active_kid = settings.signing_active_kid
        if keys and active_kid not in keys:
            msg = "SIGNING_ACTIVE_KID is missing from SIGNING_KEYS."
            raise SigningKeyError(msg)
        return cls(keys=keys, active_kid=active_kid)

    @property
    def active(self) -> SigningKey:
        """Return the only key permitted to create signatures."""
        if not self.active_kid or self.active_kid not in self.keys:
            msg = "No active Ed25519 signing key is configured."
            raise SigningKeyError(msg)
        return self.keys[self.active_kid]

    def get(self, kid: str) -> SigningKey:
        """Look up a key by id; retired keys remain usable for verification."""
        key = self.keys.get(kid)
        if key is None:
            msg = f"Unknown signing key id: {kid}."
            raise SigningKeyError(msg)
        return key

    def jwks(self) -> dict[str, list[dict[str, Any]]]:
        """Public JWKS; every old key stays listed until it is removed."""
        entries = [
            {
                "kty": "OKP",
                "crv": "Ed25519",
                "kid": key.kid,
                "x": key.public_b64url,
                "alg": "EdDSA",
                "use": "sig",
                "status": "active" if key.kid == self.active_kid else "retired",
            }
            for key in sorted(self.keys.values(), key=lambda item: item.kid)
        ]
        return {"keys": entries}


@lru_cache(maxsize=1)
def get_key_ring() -> KeyRing:
    """Return the cached ring shared by the API, workers and CLI."""
    return KeyRing.from_settings(get_settings())


def warm_up_signing_keys() -> KeyRing:
    """Fail process startup on a malformed or incomplete key ring."""
    return get_key_ring()
