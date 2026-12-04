"""Independent verification of the platform's signed decision contract.

The receiver never re-serialises the webhook body for signature verification:
it verifies the raw bytes, then independently canonicalises the parsed payload
and requires the two byte strings to match exactly.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PAYLOAD_FIELDS = frozenset(
    {
        "version",
        "decision_id",
        "session_id",
        "client_reference",
        "bank_id",
        "outcome",
        "decided_at",
        "issued_at",
        "expires_at",
        "nonce",
        "kid",
        "summary",
        "reason_codes",
        "decision_source",
    }
)
REQUIRED_FIELDS = PAYLOAD_FIELDS - {"reason_codes", "decision_source"}
SUMMARY_FIELDS = frozenset({"id_document", "biometric", "automated_checks"})
OUTCOMES = frozenset({"verified", "rejected", "pending_manual_review", "cancelled"})
REASON_OUTCOMES = frozenset({"rejected", "cancelled"})
_CLIENT_REFERENCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")
_REASON_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")

HEADER_NAMES = (
    "decision_id",
    "delivery_id",
    "timestamp",
    "kid",
    "signature",
    "nonce",
)
_HTTP_HEADER_ALIASES = {
    "X-EKYC-Decision-Id": "decision_id",
    "X-EKYC-Delivery-Id": "delivery_id",
    "X-EKYC-Timestamp": "timestamp",
    "X-EKYC-Kid": "kid",
    "X-EKYC-Signature": "signature",
    "X-EKYC-Nonce": "nonce",
}


class VerificationError(Exception):
    """A rejected webhook with a stable, non-sensitive public error code."""

    def __init__(self, status_code: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class VerifiedDecision:
    """The verified payload and the transport metadata that must agree with it."""

    payload: dict[str, Any]
    canonical: bytes
    signature: str
    kid: str
    delivery_id: str
    timestamp: str


def _b64url_decode(value: str, *, code: str) -> bytes:
    if not value or not _B64URL_RE.fullmatch(value):
        msg = f"{code} is not unpadded base64url."
        raise VerificationError(400, code, msg)
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, binascii.Error) as exc:
        msg = f"{code} is not valid base64url."
        raise VerificationError(400, code, msg) from exc


def _parse_timestamp(value: Any, *, code: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        msg = f"{code} must be UTC ISO-8601 ending in Z."
        raise VerificationError(400, code, msg)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        msg = f"{code} is not a valid timestamp."
        raise VerificationError(400, code, msg) from exc
    return parsed.astimezone(UTC)


def canonical_bytes(payload: dict[str, Any]) -> bytes:
    """Validate a payload and return its exact canonical byte representation."""
    if not isinstance(payload, dict):
        msg = "Webhook body must be a JSON object."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    unknown = set(payload) - PAYLOAD_FIELDS
    if unknown:
        msg = f"Unexpected payload fields: {sorted(unknown)}."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    missing = REQUIRED_FIELDS - set(payload)
    if missing:
        msg = f"Missing payload fields: {sorted(missing)}."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    if payload["version"] != 1:
        msg = "Unsupported payload version."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    summary = payload["summary"]
    if not isinstance(summary, dict) or set(summary) != SUMMARY_FIELDS:
        msg = "Payload summary must contain exactly three boolean flags."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    if any(not isinstance(value, bool) for value in summary.values()):
        msg = "Payload summary flags must be booleans."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    if payload.get("decision_source") not in {None, "automated", "manual"}:
        msg = "decision_source must be automated or manual."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    reference = payload["client_reference"]
    if reference is not None and (
        not isinstance(reference, str) or not _CLIENT_REFERENCE_RE.fullmatch(reference)
    ):
        msg = "client_reference must be opaque."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    if payload["outcome"] not in OUTCOMES:
        msg = "Unknown decision outcome."
        raise VerificationError(400, "INVALID_PAYLOAD", msg)
    if "reason_codes" in payload:
        if payload["outcome"] not in REASON_OUTCOMES:
            msg = "reason_codes are not allowed for this outcome."
            raise VerificationError(400, "INVALID_PAYLOAD", msg)
        codes = payload["reason_codes"]
        if not isinstance(codes, list) or any(
            not isinstance(code, str) or not _REASON_CODE_RE.fullmatch(code) for code in codes
        ):
            msg = "reason_codes must be stable uppercase codes."
            raise VerificationError(400, "INVALID_PAYLOAD", msg)
    for field in ("decision_id", "session_id", "bank_id", "nonce", "kid"):
        if not isinstance(payload[field], str) or not payload[field]:
            msg = f"{field} must be a non-empty string."
            raise VerificationError(400, "INVALID_PAYLOAD", msg)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _http_fetch(url: str) -> dict[str, Any]:
    """Fetch JWKS from the platform over plain HTTP on the dev Compose network."""
    try:
        response = httpx.get(url, timeout=5.0, trust_env=False)
        response.raise_for_status()
        document = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        msg = "JWKS is temporarily unavailable."
        raise VerificationError(503, "JWKS_UNAVAILABLE", msg) from exc
    if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
        msg = "JWKS document is malformed."
        raise VerificationError(400, "JWKS_MALFORMED", msg)
    return cast_document(document)


def cast_document(document: dict[str, Any]) -> dict[str, Any]:
    """Return a validated JWKS document (kept separate for readable typing)."""
    return {"keys": document["keys"]}


class JwksCache:
    """Time-bounded in-memory JWKS cache that refetches once for unknown kids."""

    def __init__(
        self,
        url: str,
        ttl_seconds: float,
        fetcher: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._url = url
        self._ttl = ttl_seconds
        self._fetcher = fetcher or (lambda: _http_fetch(url))
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, Any]] = {}
        self._fetched_monotonic: float | None = None
        self._fetched_at: datetime | None = None

    def refresh(self) -> None:
        """Replace the cache with the keys currently published by the platform."""
        document = self._fetcher()
        keys: dict[str, dict[str, Any]] = {}
        for entry in document["keys"]:
            if not isinstance(entry, dict):
                msg = "JWKS key entry is malformed."
                raise VerificationError(400, "JWKS_MALFORMED", msg)
            kid = entry.get("kid")
            if not isinstance(kid, str) or not kid:
                msg = "JWKS entry has no kid."
                raise VerificationError(400, "JWKS_MALFORMED", msg)
            if entry.get("kty") != "OKP" or entry.get("crv") != "Ed25519":
                msg = "Only Ed25519 OKP keys are supported."
                raise VerificationError(400, "JWKS_MALFORMED", msg)
            if entry.get("alg") != "EdDSA" or entry.get("use") != "sig":
                msg = "JWKS key is not marked for EdDSA signatures."
                raise VerificationError(400, "JWKS_MALFORMED", msg)
            if entry.get("status") not in {"active", "retired"}:
                msg = "JWKS key status must be active or retired."
                raise VerificationError(400, "JWKS_MALFORMED", msg)
            x = entry.get("x")
            if not isinstance(x, str) or len(_b64url_decode(x, code="JWKS_X")) != 32:
                msg = "JWKS public key must be 32 raw bytes."
                raise VerificationError(400, "JWKS_MALFORMED", msg)
            keys[kid] = entry
        with self._lock:
            self._keys = keys
            self._fetched_monotonic = time.monotonic()
            self._fetched_at = datetime.now(UTC)

    def get(self, kid: str, *, force: bool = False) -> dict[str, Any] | None:
        """Return a cached key, refreshing a stale hit or an explicit refetch.

        A cold or unknown kid does not refresh here: the caller makes exactly
        one forced refetch before rejecting the webhook.
        """
        with self._lock:
            fresh = (
                self._fetched_monotonic is not None
                and time.monotonic() - self._fetched_monotonic < self._ttl
            )
            cached = self._keys.get(kid)
        if force or (cached is not None and not fresh):
            self.refresh()
        with self._lock:
            return self._keys.get(kid)

    def snapshot(self) -> dict[str, Any]:
        """Return non-secret diagnostics for the health endpoint."""
        with self._lock:
            return {
                "url": self._url,
                "keys": len(self._keys),
                "fetched_at": (
                    self._fetched_at.isoformat().replace("+00:00", "Z")
                    if self._fetched_at is not None
                    else None
                ),
            }


def verify_webhook(
    raw_body: bytes,
    headers: Mapping[str, str],
    cache: JwksCache,
    *,
    now: datetime | None = None,
    tolerance_seconds: int = 300,
) -> VerifiedDecision:
    """Verify headers, canonical bytes, kid and signature; enforce replay limits."""
    # Accept either the HTTP header spelling or the receiver's internal names.
    supplied = dict(headers)
    for http_name, internal_name in _HTTP_HEADER_ALIASES.items():
        if internal_name not in supplied and http_name in supplied:
            supplied[internal_name] = supplied[http_name]
    headers = supplied
    for name in HEADER_NAMES:
        if not headers.get(name):
            msg = f"Missing X-EKYC header: {name}."
            raise VerificationError(400, "MISSING_HEADER", msg)

    current = (now or datetime.now(UTC)).astimezone(UTC)
    sent_at = _parse_timestamp(headers["timestamp"], code="X-EKYC-Timestamp")
    if abs((current - sent_at).total_seconds()) > tolerance_seconds:
        msg = "X-EKYC-Timestamp is outside the allowed window."
        raise VerificationError(400, "TIMESTAMP_OUT_OF_WINDOW", msg)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = "Webhook body is not valid UTF-8 JSON."
        raise VerificationError(400, "INVALID_JSON", msg) from exc
    if not isinstance(payload, dict):
        msg = "Webhook body must be a JSON object."
        raise VerificationError(400, "INVALID_JSON", msg)
    canonical = canonical_bytes(payload)
    if canonical != raw_body:
        msg = "Webhook body is not the canonical signed bytes."
        raise VerificationError(400, "NON_CANONICAL_BODY", msg)

    if payload["kid"] != headers["kid"]:
        msg = "Header kid does not match the payload."
        raise VerificationError(401, "KID_MISMATCH", msg)
    if payload["decision_id"] != headers["decision_id"]:
        msg = "Header decision id does not match the payload."
        raise VerificationError(401, "DECISION_ID_MISMATCH", msg)
    if payload["nonce"] != headers["nonce"]:
        msg = "Header nonce does not match the payload."
        raise VerificationError(401, "NONCE_MISMATCH", msg)
    try:
        delivery_uuid = uuid.UUID(headers["delivery_id"])
    except ValueError as exc:
        msg = "X-EKYC-Delivery-Id is not a UUID."
        raise VerificationError(400, "INVALID_DELIVERY_ID", msg) from exc
    if delivery_uuid.version != 5:
        msg = "X-EKYC-Delivery-Id must be a stable UUIDv5."
        raise VerificationError(400, "INVALID_DELIVERY_ID", msg)

    key = cache.get(headers["kid"])
    if key is None:
        # A rotated kid may be newer than the cached document: fetch exactly
        # once more before rejecting it.
        key = cache.get(headers["kid"], force=True)
    if key is None:
        msg = "Unknown signing kid."
        raise VerificationError(401, "UNKNOWN_KID", msg)

    signature = _b64url_decode(headers["signature"], code="X-EKYC-Signature")
    if len(signature) != 64:
        msg = "X-EKYC-Signature must be 64 raw bytes."
        raise VerificationError(400, "INVALID_SIGNATURE", msg)
    public_bytes = _b64url_decode(str(key["x"]), code="JWKS_X")
    try:
        Ed25519PublicKey.from_public_bytes(public_bytes).verify(signature, raw_body)
    except InvalidSignature as exc:
        msg = "Signature verification failed."
        raise VerificationError(401, "SIGNATURE_INVALID", msg) from exc

    expires_at = _parse_timestamp(payload["expires_at"], code="expires_at")
    issued_at = _parse_timestamp(payload["issued_at"], code="issued_at")
    decided_at = _parse_timestamp(payload["decided_at"], code="decided_at")
    if current >= expires_at:
        msg = "Signed decision has expired."
        raise VerificationError(400, "EXPIRED_DECISION", msg)
    if decided_at > issued_at or issued_at >= expires_at:
        msg = "Signed decision timestamps are inconsistent."
        raise VerificationError(400, "INVALID_TIMESTAMPS", msg)
    if issued_at > current + timedelta(seconds=tolerance_seconds):
        msg = "Signed decision was issued in the future."
        raise VerificationError(400, "INVALID_TIMESTAMPS", msg)

    return VerifiedDecision(
        payload=payload,
        canonical=canonical,
        signature=headers["signature"],
        kid=headers["kid"],
        delivery_id=headers["delivery_id"],
        timestamp=headers["timestamp"],
    )
