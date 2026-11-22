"""National ID structure: published rules only, no invented check digit."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.enums import Gender
from app.core.national_id import (
    NATIONAL_ID_LENGTH,
    NationalIdIssue,
    normalize_digits,
    parse_national_id,
)

_VALID = "29505011412379"  # 2 | 95-05-01 | 14 (Giza) | ... | 7 (male) | 9
_TODAY = date(2026, 1, 1)


def test_valid_id_exposes_date_gender_and_governorate() -> None:
    info = parse_national_id(_VALID, today=_TODAY)

    assert not isinstance(info, NationalIdIssue)
    assert info.normalized == _VALID
    assert info.date_of_birth == date(1995, 5, 1)
    assert info.gender is Gender.MALE
    assert info.governorate_code == "14"


@pytest.mark.parametrize(
    ("value", "issue"),
    [
        (_VALID[:-1], NationalIdIssue.LENGTH),
        (f"{_VALID}0", NationalIdIssue.LENGTH),
        (_VALID[:-1] + "X", NationalIdIssue.DIGITS),
        ("1" + _VALID[1:], NationalIdIssue.CENTURY),
        ("29502301412379", NationalIdIssue.DATE),
        ("29505011412379".replace("0501", "0230", 1), NationalIdIssue.DATE),
        ("33001011412379", NationalIdIssue.FUTURE_DATE),
        ("29505019912379", NationalIdIssue.GOVERNORATE),
    ],
)
def test_each_published_rule_rejects_bad_input(value: str, issue: NationalIdIssue) -> None:
    assert parse_national_id(value, today=_TODAY) == issue


def test_century_two_and_three_select_the_right_century() -> None:
    info_1900s = parse_national_id(_VALID, today=_TODAY)
    info_2000s = parse_national_id("30505011412379", today=_TODAY)

    assert not isinstance(info_1900s, NationalIdIssue)
    assert not isinstance(info_2000s, NationalIdIssue)
    assert info_1900s.date_of_birth.year == 1995
    assert info_2000s.date_of_birth.year == 2005


def test_gender_is_the_parity_of_digit_thirteen() -> None:
    female = parse_national_id("29505011412389", today=_TODAY)

    assert not isinstance(female, NationalIdIssue)
    assert female.gender is Gender.FEMALE


def test_born_abroad_governorate_88_is_accepted() -> None:
    info = parse_national_id("29505018812379", today=_TODAY)

    assert not isinstance(info, NationalIdIssue)
    assert info.governorate_code == "88"


def test_arabic_indic_digits_are_normalised_first() -> None:
    arabic = "٢٩٥٠٥٠١١٤١٢٣٧٩"

    assert normalize_digits(arabic) == _VALID
    assert parse_national_id(arabic, today=_TODAY) == parse_national_id(_VALID, today=_TODAY)


def test_no_check_digit_is_invented_any_final_digit_is_accepted() -> None:
    for last_digit in "0123456789":
        info = parse_national_id(_VALID[:-1] + last_digit, today=_TODAY)
        assert not isinstance(info, NationalIdIssue)


def test_length_constant_matches_the_specification() -> None:
    assert NATIONAL_ID_LENGTH == 14
