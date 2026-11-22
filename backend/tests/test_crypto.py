"""Tests for AES-GCM envelopes, key rotation and HMAC blind indexes."""

from __future__ import annotations

import pytest

from app.core.crypto import blind_index, decrypt, encrypt
from app.core.errors import CryptographyError


def test_encrypt_decrypt_round_trip() -> None:
    token = encrypt("Ahmed Ali")

    assert token.startswith("enc:v1:")
    assert "Ahmed Ali" not in token
    assert decrypt(token) == "Ahmed Ali"


def test_decrypt_uses_the_version_embedded_in_the_envelope() -> None:
    old_token = encrypt("old record", version="v1")
    new_token = encrypt("new record", version="v2")

    assert new_token.startswith("enc:v2:")
    assert decrypt(old_token) == "old record"
    assert decrypt(new_token) == "new record"


def test_unknown_version_is_rejected() -> None:
    with pytest.raises(CryptographyError):
        encrypt("unreadable", version="v99")


def test_tampered_ciphertext_is_rejected() -> None:
    token = encrypt("sensitive")
    prefix, version, payload = token.split(":", 2)
    tampered = f"{prefix}:{version}:{payload[:-4]}AAAA"

    with pytest.raises(CryptographyError):
        decrypt(tampered)


def test_blind_index_is_deterministic_and_normalises_digits() -> None:
    arabic_indic = "١٢٣٤٥٦٧٨٩٠١٢٣٤"
    ascii_digits = "12345678901234"

    assert blind_index(ascii_digits) == blind_index(ascii_digits)
    assert blind_index(arabic_indic) == blind_index(ascii_digits)
    assert blind_index(ascii_digits) != ascii_digits
    assert blind_index(ascii_digits) != blind_index("12345678901235")
