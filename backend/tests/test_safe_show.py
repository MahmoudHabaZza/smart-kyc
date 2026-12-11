from scripts.safe_show import mask_text


def test_masks_database_url_userinfo_password() -> None:
    result = mask_text("DATABASE_URL=postgresql://app:db-password@db.example/app\n")
    assert "db-password" not in result
    assert "postgresql://****@db.example/app" in result


def test_masks_multiline_signing_key_block() -> None:
    source = (
        "SIGNING_KEY: |\n  -----BEGIN PRIVATE KEY-----\n"
        "  a-private-key-line\n  -----END PRIVATE KEY-----\nNEXT: visible\n"
    )
    result = mask_text(source)
    assert "PRIVATE KEY" not in result
    assert "a-private-key-line" not in result
    assert "NEXT: visible" in result


def test_masks_sensitive_values_and_long_encoded_values() -> None:
    source = "api_token=token-value\nPUBLIC_VALUE=0123456789abcdef0123456789abcdef\n"
    result = mask_text(source)
    assert "token-value" not in result
    assert "0123456789abcdef0123456789abcdef" not in result
    assert "PUBLIC_VALUE=[REDACTED]" in result
