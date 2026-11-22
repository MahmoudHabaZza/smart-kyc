"""Structural validation for the Egyptian national ID.

Only officially published structure is checked: 14 decimal digits, century
marker, a real (non-future) calendar date, a known governorate code, and the
gender parity of digit 13. **There is no check-digit validation**: its
algorithm is not officially published, so inventing one would reject valid IDs.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from app.core.enums import Gender

NATIONAL_ID_LENGTH = 14

# Governorates 01-25 plus 88 for applicants born abroad. Kept as an explicit
# constant table so the accepted set is reviewable and testable.
GOVERNORATE_CODES: frozenset[str] = frozenset({f"{number:02d}" for number in range(1, 26)} | {"88"})


class NationalIdIssue(StrEnum):
    """Stable reasons why a national ID is structurally invalid."""

    LENGTH = "NATIONAL_ID_LENGTH"
    DIGITS = "NATIONAL_ID_DIGITS"
    CENTURY = "NATIONAL_ID_CENTURY"
    DATE = "NATIONAL_ID_DATE"
    FUTURE_DATE = "NATIONAL_ID_FUTURE_DATE"
    GOVERNORATE = "NATIONAL_ID_GOVERNORATE"


@dataclass(frozen=True)
class NationalIdInfo:
    """Fields that can be derived from a structurally valid national ID."""

    normalized: str
    date_of_birth: date
    gender: Gender
    governorate_code: str


def normalize_digits(value: str) -> str:
    """Normalise Unicode digits (including Arabic-Indic) to ASCII digits."""
    normalised = unicodedata.normalize("NFKC", value).strip()
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char for char in normalised
    )


def parse_national_id(value: str, *, today: date | None = None) -> NationalIdInfo | NationalIdIssue:
    """Parse and structurally validate ``value`` without any check digit rule."""
    normalized = normalize_digits(value)
    if len(normalized) != NATIONAL_ID_LENGTH:
        return NationalIdIssue.LENGTH
    if not normalized.isascii() or not normalized.isdigit():
        return NationalIdIssue.DIGITS

    century = normalized[0]
    if century not in {"2", "3"}:
        return NationalIdIssue.CENTURY

    year = (1900 if century == "2" else 2000) + int(normalized[1:3])
    try:
        date_of_birth = date(year, int(normalized[3:5]), int(normalized[5:7]))
    except ValueError:
        return NationalIdIssue.DATE
    if date_of_birth > (today or date.today()):
        return NationalIdIssue.FUTURE_DATE

    governorate_code = normalized[7:9]
    if governorate_code not in GOVERNORATE_CODES:
        return NationalIdIssue.GOVERNORATE

    # Digit 13 (index 12) encodes gender: odd = male, even = female.
    gender = Gender.MALE if int(normalized[12]) % 2 == 1 else Gender.FEMALE
    return NationalIdInfo(
        normalized=normalized,
        date_of_birth=date_of_birth,
        gender=gender,
        governorate_code=governorate_code,
    )
