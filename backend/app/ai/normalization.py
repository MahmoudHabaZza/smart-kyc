"""Shared normalisation applied to provider output before it reaches a stage."""

from __future__ import annotations

# U+0660..U+0669 and U+06F0..U+06F9 are the two Arabic digit ranges.
_ARABIC_TO_ASCII = str.maketrans(
    {
        **{chr(0x0660 + index): str(index) for index in range(10)},
        **{chr(0x06F0 + index): str(index) for index in range(10)},
    }
)


def normalize_digits(value: str) -> str:
    """Convert Arabic-Indic and Extended Arabic-Indic digits to ASCII."""
    return value.translate(_ARABIC_TO_ASCII)
