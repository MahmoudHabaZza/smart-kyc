"""Defence-in-depth sanitizer: audit metadata never contains PII."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_KEYS = frozenset(
    {
        "full_name",
        "name",
        "first_name",
        "last_name",
        "national_id",
        "nin",
        "ssn",
        "dob",
        "date_of_birth",
        "address",
        "email",
        "email_address",
        "phone",
        "mobile",
        "password",
        "token",
        "secret",
        "api_key",
        "image",
        "document",
        "raw_ocr",
        "ocr_text",
        "ip",
        "ip_address",
        "user_agent",
    }
)
_NATIONAL_ID_RE = re.compile(r"(?<!\d)\d{14}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _redact_string(value: str) -> str:
    """Scrub values that look like a national ID or email address."""
    value = _NATIONAL_ID_RE.sub(REDACTED, value)
    return _EMAIL_RE.sub(REDACTED, value)


def sanitize_metadata(value: Any) -> Any:
    """Recursively remove PII-like keys and values from audit metadata.

    Safe values (IDs, enum values, reason codes, counts, booleans) are kept so
    the audit trail stays useful. Unknown object types are stringified *after*
    redaction checks, so callers should only pass JSON primitives here.
    """
    if isinstance(value, dict):
        return {
            str(key): REDACTED if str(key).lower() in _SENSITIVE_KEYS else sanitize_metadata(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_metadata(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return _redact_string(str(value))
