"""Per-field validation of personal information, including national ID cross-checks."""

from __future__ import annotations

from datetime import date

from app.core.enums import Gender
from app.core.errors import FieldErrorCode
from app.modules.client.validation import normalize_name, validate_personal_info

_TODAY = date(2026, 1, 1)
_VALID_ID = "29505011412379"  # 1995-05-01, male, Giza


def _payload(**overrides: str) -> dict[str, str]:
    payload = {
        "full_name": "Ahmed Mohamed",
        "date_of_birth": "1995-05-01",
        "address": "12 Nile Street, Cairo",
        "national_id": _VALID_ID,
        "gender": "male",
    }
    payload.update(overrides)
    return payload


def _codes(payload: dict[str, str]) -> set[FieldErrorCode]:
    result = validate_personal_info(payload, min_age_years=18, today=_TODAY)
    return {issue.code for issue in result.issues}


def test_valid_payload_is_normalised_and_accepted() -> None:
    result = validate_personal_info(_payload(), min_age_years=18, today=_TODAY)

    assert result.is_valid
    assert result.info is not None
    assert result.info.full_name == "Ahmed Mohamed"
    assert result.info.date_of_birth == date(1995, 5, 1)
    assert result.info.national_id == _VALID_ID
    assert result.info.gender is Gender.MALE


def test_missing_fields_have_stable_required_codes() -> None:
    result = validate_personal_info({}, min_age_years=18, today=_TODAY)

    assert {issue.field for issue in result.issues} == {
        "full_name",
        "date_of_birth",
        "address",
        "national_id",
        "gender",
    }
    assert all(issue.code is FieldErrorCode.REQUIRED for issue in result.issues)


def test_name_validation_and_normalisation() -> None:
    assert normalize_name("  Ah\u064emed   Mohamed  ") == "Ahmed Mohamed"
    assert FieldErrorCode.NAME_FORMAT in _codes(_payload(full_name="Ahmed123"))
    assert FieldErrorCode.NAME_LENGTH in _codes(_payload(full_name="A"))
    assert FieldErrorCode.NAME_LENGTH in _codes(_payload(full_name="A" * 121))
    assert validate_personal_info(
        _payload(full_name="أحمد محمد"), min_age_years=18, today=_TODAY
    ).is_valid


def test_arabic_name_variants_that_must_match_normalize_identically() -> None:
    canonical = normalize_name("أحمد محمد")
    must_match = (
        "أَحْمَدُ مُحَمَّدٌ",  # Arabic diacritics are removed.
        "أحمد   محمد",  # Repeated whitespace is collapsed.
        "أحمد\u200f محمد",  # Format marks are removed.
    )
    assert canonical == "أحمد محمد"
    assert all(normalize_name(variant) == canonical for variant in must_match)
    assert all(
        validate_personal_info(_payload(full_name=variant), min_age_years=18, today=_TODAY).is_valid
        for variant in must_match
    )


def test_arabic_name_variants_that_must_not_match_are_rejected() -> None:
    canonical = normalize_name("أحمد محمد")
    must_not_match = (
        "أحمد محمود",  # Different second name.
        "محمد أحمد",  # Reversed name order.
        "أحمد محمد علي",  # Extra name component.
        "أحمد ١٢٣",  # Arabic-Indic digits are still digits.
    )
    assert all(normalize_name(variant) != canonical for variant in must_not_match)
    assert _codes(_payload(full_name="أحمد محمود")) == set()
    assert _codes(_payload(full_name="محمد أحمد")) == set()
    assert _codes(_payload(full_name="أحمد محمد علي")) == set()
    assert FieldErrorCode.NAME_FORMAT in _codes(_payload(full_name="أحمد ١٢٣"))


def test_date_of_birth_rules() -> None:
    assert FieldErrorCode.DOB_FORMAT in _codes(_payload(date_of_birth="not-a-date"))
    assert FieldErrorCode.DOB_FUTURE in _codes(_payload(date_of_birth="2030-01-01"))
    assert FieldErrorCode.DOB_UNDERAGE in _codes(_payload(date_of_birth="2015-01-01"))
    assert validate_personal_info(
        _payload(date_of_birth="1995-05-01"), min_age_years=18, today=_TODAY
    ).is_valid


def test_address_and_gender_rules() -> None:
    assert FieldErrorCode.ADDRESS_LENGTH in _codes(_payload(address="abcd"))
    assert FieldErrorCode.GENDER_FORMAT in _codes(_payload(gender="other"))


def test_national_id_structure_codes_are_reported_per_field() -> None:
    assert FieldErrorCode.NATIONAL_ID_LENGTH in _codes(_payload(national_id="123"))
    assert FieldErrorCode.NATIONAL_ID_DIGITS in _codes(_payload(national_id=_VALID_ID[:-1] + "X"))
    assert FieldErrorCode.NATIONAL_ID_CENTURY in _codes(_payload(national_id="1" + _VALID_ID[1:]))
    assert FieldErrorCode.NATIONAL_ID_DATE in _codes(_payload(national_id="29502301412379"))
    assert FieldErrorCode.NATIONAL_ID_GOVERNORATE in _codes(_payload(national_id="29505019912379"))


def test_national_id_cross_checks_dob_and_gender() -> None:
    result = validate_personal_info(
        _payload(date_of_birth="1996-05-01"), min_age_years=18, today=_TODAY
    )
    assert {issue.code for issue in result.issues} == {FieldErrorCode.NATIONAL_ID_DOB_MISMATCH}

    result = validate_personal_info(_payload(gender="female"), min_age_years=18, today=_TODAY)
    assert {issue.code for issue in result.issues} == {FieldErrorCode.NATIONAL_ID_GENDER_MISMATCH}


def test_arabic_indic_digits_are_accepted_everywhere() -> None:
    arabic_id = "٢٩٥٠٥٠١١٤١٢٣٧٩"
    result = validate_personal_info(
        _payload(
            date_of_birth="\u0661\u0669\u0669\u0665-\u0660\u0665-\u0660\u0661",
            national_id=arabic_id,
        ),
        min_age_years=18,
        today=_TODAY,
    )

    assert result.is_valid
    assert result.info is not None
    assert result.info.national_id == _VALID_ID
    assert result.info.date_of_birth == date(1995, 5, 1)


def test_no_check_digit_rule_rejects_nothing_extra() -> None:
    for last_digit in "0123456789":
        result = validate_personal_info(
            _payload(national_id=_VALID_ID[:-1] + last_digit),
            min_age_years=18,
            today=_TODAY,
        )
        assert result.is_valid
