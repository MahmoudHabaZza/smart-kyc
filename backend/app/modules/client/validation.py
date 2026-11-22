"""Field-level validation of applicant personal information.

Every failure returns a stable per-field code; no validation error consumes a
stage retry counter. The national ID checks are the published structure rules
only (see ``app.core.national_id``).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date

from app.core.enums import Gender
from app.core.errors import FieldErrorCode, FieldIssue
from app.core.national_id import (
    NationalIdInfo,
    NationalIdIssue,
    normalize_digits,
    parse_national_id,
)

_NAME_PUNCTUATION = frozenset(" -'.,\u2019")
_MIN_ADDRESS_LENGTH = 5
_MAX_ADDRESS_LENGTH = 300
_MIN_NAME_LENGTH = 2
_MAX_NAME_LENGTH = 120


@dataclass(frozen=True)
class PersonalInfo:
    """Normalised, validated applicant data ready for encrypted storage."""

    full_name: str
    date_of_birth: date
    address: str
    national_id: str
    gender: Gender


@dataclass(frozen=True)
class ValidationResult:
    """Either a valid payload or the list of field-level failures."""

    info: PersonalInfo | None
    issues: list[FieldIssue]

    @property
    def is_valid(self) -> bool:
        """Whether the payload can be persisted."""
        return self.info is not None and not self.issues


def normalize_name(value: str) -> str:
    """Collapse whitespace, Arabic diacritics and localised digits in a name."""
    text = unicodedata.normalize("NFKC", value)
    text = "".join(char for char in text if unicodedata.category(char) not in {"Mn", "Cf"})
    return " ".join(normalize_digits(text).split())


def _name_is_valid(value: str) -> bool:
    if not _MIN_NAME_LENGTH <= len(value) <= _MAX_NAME_LENGTH:
        return False
    if any(not (char.isalpha() or char in _NAME_PUNCTUATION) for char in value):
        return False
    return any(char.isalpha() for word in value.split() for char in word)


def validate_personal_info(
    payload: dict[str, str], *, min_age_years: int, today: date | None = None
) -> ValidationResult:
    """Validate all fields together so the client can fix them in one round trip."""
    today = today or date.today()
    issues: list[FieldIssue] = []
    values: dict[str, str] = {}

    for field in ("full_name", "date_of_birth", "address", "national_id", "gender"):
        raw = payload.get(field, "")
        if not isinstance(raw, str) or not raw.strip():
            issues.append(FieldIssue(field=field, code=FieldErrorCode.REQUIRED))
        else:
            values[field] = raw.strip()

    parsed_dob: date | None = None
    if "date_of_birth" in values:
        try:
            parsed_dob = date.fromisoformat(normalize_digits(values["date_of_birth"]))
        except ValueError:
            issues.append(FieldIssue(field="date_of_birth", code=FieldErrorCode.DOB_FORMAT))
        else:
            if parsed_dob > today:
                issues.append(FieldIssue(field="date_of_birth", code=FieldErrorCode.DOB_FUTURE))
            else:
                age = (
                    today.year
                    - parsed_dob.year
                    - ((today.month, today.day) < (parsed_dob.month, parsed_dob.day))
                )
                if age < min_age_years:
                    issues.append(
                        FieldIssue(field="date_of_birth", code=FieldErrorCode.DOB_UNDERAGE)
                    )

    normalized_name = ""
    if "full_name" in values:
        normalized_name = normalize_name(values["full_name"])
        code = (
            FieldErrorCode.NAME_LENGTH
            if not _MIN_NAME_LENGTH <= len(normalized_name) <= _MAX_NAME_LENGTH
            else FieldErrorCode.NAME_FORMAT
            if not _name_is_valid(normalized_name)
            else None
        )
        if code is not None:
            issues.append(FieldIssue(field="full_name", code=code))

    normalized_address = ""
    if "address" in values:
        normalized_address = " ".join(values["address"].split())
        if not _MIN_ADDRESS_LENGTH <= len(normalized_address) <= _MAX_ADDRESS_LENGTH:
            issues.append(FieldIssue(field="address", code=FieldErrorCode.ADDRESS_LENGTH))

    gender: Gender | None = None
    if "gender" in values:
        try:
            gender = Gender(values["gender"].lower())
        except ValueError:
            issues.append(FieldIssue(field="gender", code=FieldErrorCode.GENDER_FORMAT))

    parsed_id: NationalIdInfo | None = None
    if "national_id" in values:
        national_id_result = parse_national_id(values["national_id"], today=today)
        if isinstance(national_id_result, NationalIdIssue):
            issues.append(
                FieldIssue(field="national_id", code=FieldErrorCode(national_id_result.value))
            )
        else:
            parsed_id = national_id_result
            if parsed_dob is not None and parsed_id.date_of_birth != parsed_dob:
                issues.append(
                    FieldIssue(field="national_id", code=FieldErrorCode.NATIONAL_ID_DOB_MISMATCH)
                )
            if gender is not None and parsed_id.gender != gender:
                issues.append(
                    FieldIssue(field="national_id", code=FieldErrorCode.NATIONAL_ID_GENDER_MISMATCH)
                )

    if issues or parsed_dob is None or gender is None or parsed_id is None:
        return ValidationResult(info=None, issues=issues)

    return ValidationResult(
        info=PersonalInfo(
            full_name=normalized_name,
            date_of_birth=parsed_dob,
            address=normalized_address,
            national_id=parsed_id.normalized,
            gender=gender,
        ),
        issues=[],
    )
