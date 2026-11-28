"""Client-disclosure guardrails for automated verification.

Client-facing payloads use one generic stage label and never carry internal
stage names, reason codes, gate statuses or provider details. The helpers here
are small enough to be used by production responses, tests and the dev-only
smoke script without pulling in application models.
"""

from __future__ import annotations

import re
from typing import Any

AUTOMATED_CLIENT_STAGE = "automated_checks"

FORBIDDEN_CLIENT_TERMS = ("blacklist", "government", "gov", "screening", "watchlist")

# Underscores are separators for internal codes, so use explicit alphanumeric
# boundaries instead of ``\\b``. This catches ``blacklist_screening`` and
# ``GOV_UNAVAILABLE`` without flagging the legitimate field ``governorate``.
_TERM_PATTERN = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(FORBIDDEN_CLIENT_TERMS) + r")(?![a-z0-9])",
    re.IGNORECASE,
)


def internal_terms_in_payload(payload: Any) -> list[str]:
    """Return forbidden internal terms found in any key or string value."""
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                if isinstance(key, str):
                    found.update(match.group(0).lower() for match in _TERM_PATTERN.finditer(key))
                walk(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                walk(nested)
        elif isinstance(value, str):
            found.update(match.group(0).lower() for match in _TERM_PATTERN.finditer(value))

    walk(payload)
    return sorted(found)


def assert_no_internal_automated_terms(payload: Any) -> None:
    """Fail when a client-facing payload reveals an automated-check internal."""
    found = internal_terms_in_payload(payload)
    if found:
        raise AssertionError(f"Client response leaked internal automated terms: {found}")
