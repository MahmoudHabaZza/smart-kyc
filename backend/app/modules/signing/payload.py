"""Canonical, versioned decision payloads for bank verification.

The byte representation is part of the signature contract: sorted keys, no
whitespace, UTF-8 and no PII, scores, thresholds or images. Adding a field
requires a new payload version and updated test vectors.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.enums import DecisionOutcome
from app.core.errors import ErrorCode

PAYLOAD_VERSION = 1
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
        "reason_codes",
        "summary",
        "decision_source",
    }
)
SUMMARY_FIELDS = frozenset({"id_document", "biometric", "automated_checks"})
_REASON_OUTCOMES = frozenset({DecisionOutcome.REJECTED, DecisionOutcome.CANCELLED})
# A bank's reference is an opaque identifier, never a name/email/address. The
# narrow alphabet also keeps the canonical payload free of accidental PII.
_CLIENT_REFERENCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")
# Only stable codes defined by the application may be signed. Free-form caller
# input must never enter the signed payload, even if it reaches a Decision row.
_SIGNED_REASON_CODES = frozenset(item.value for item in ErrorCode)


def iso_utc(value: datetime) -> str:
    """Return microsecond-precision UTC ISO text ending in ``Z``."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_expires_at(payload: Mapping[str, Any]) -> datetime | None:
    """Read the replay expiry from one canonical payload."""
    value = payload.get("expires_at")
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def canonical_json(payload: Mapping[str, Any]) -> bytes:
    """Serialise one validated payload to the exact signed byte string."""
    unknown = set(payload) - PAYLOAD_FIELDS
    if unknown:
        msg = f"Unexpected canonical payload fields: {sorted(unknown)}."
        raise ValueError(msg)
    missing = {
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
    } - set(payload)
    if missing:
        msg = f"Missing canonical payload fields: {sorted(missing)}."
        raise ValueError(msg)
    summary = payload["summary"]
    if not isinstance(summary, Mapping) or set(summary) != SUMMARY_FIELDS:
        msg = "Canonical payload summary must contain exactly three boolean flags."
        raise ValueError(msg)
    if any(not isinstance(value, bool) for value in summary.values()):
        msg = "Canonical payload summary flags must be booleans."
        raise ValueError(msg)
    reference = payload["client_reference"]
    if reference is not None and (
        not isinstance(reference, str) or not _CLIENT_REFERENCE_RE.fullmatch(reference)
    ):
        msg = "Canonical payload client_reference must be an opaque identifier."
        raise ValueError(msg)
    if "reason_codes" in payload:
        if DecisionOutcome(payload["outcome"]) not in _REASON_OUTCOMES:
            msg = "reason_codes may only be signed for REJECTED or CANCELLED decisions."
            raise ValueError(msg)
        codes = payload["reason_codes"]
        if not isinstance(codes, list) or any(
            not isinstance(code, str) or code not in _SIGNED_REASON_CODES for code in codes
        ):
            msg = "Canonical payload reason_codes must be known application codes."
            raise ValueError(msg)
    if payload.get("decision_source") not in {None, "automated", "manual"}:
        msg = "decision_source must be automated or manual."
        raise ValueError(msg)
    if payload["version"] != PAYLOAD_VERSION:
        msg = f"Unsupported canonical payload version: {payload['version']}."
        raise ValueError(msg)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def build_payload(
    *,
    decision_id: str,
    session_id: str,
    client_reference: str | None,
    bank_id: str,
    outcome: DecisionOutcome | str,
    decided_at: datetime,
    issued_at: datetime,
    nonce: str,
    kid: str,
    reason_codes: list[str] | None,
    summary: Mapping[str, bool],
    ttl_seconds: int,
    decision_source: str | None = None,
) -> dict[str, Any]:
    """Build a PII-free payload; reason codes are omitted for VERIFIED."""
    outcome_value = getattr(outcome, "value", outcome)
    expires_at = issued_at + timedelta(seconds=ttl_seconds)
    payload: dict[str, Any] = {
        "version": PAYLOAD_VERSION,
        "decision_id": str(decision_id),
        "session_id": str(session_id),
        "client_reference": client_reference,
        "bank_id": str(bank_id),
        "outcome": outcome_value,
        "decided_at": iso_utc(decided_at),
        "issued_at": iso_utc(issued_at),
        "expires_at": iso_utc(expires_at),
        "nonce": nonce,
        "kid": kid,
        "summary": dict(summary),
    }
    if DecisionOutcome(outcome_value) in _REASON_OUTCOMES:
        payload["reason_codes"] = list(reason_codes or [])
    if decision_source is not None:
        payload["decision_source"] = decision_source
    return payload
