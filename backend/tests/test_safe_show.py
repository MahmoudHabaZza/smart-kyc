from scripts.safe_show import mask_text, outline_python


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


def test_python_outline_hides_plain_multiline_fstring_and_bytes_literals() -> None:
    source = '''
def credential_flow(user_name="plain credential literal"):
    innocuous = "fake-user-password"
    multiline = """multi-line synthetic value
second line"""
    rendered = f"fake-token-prefix {user_name} fake-token-suffix"
    binary = b"synthetic-bytes-key"
    return rendered

def test_named_behavior():
    pass
'''
    outlined = outline_python(source)
    for literal in (
        "plain credential literal",
        "fake-user-password",
        "multi-line synthetic value",
        "second line",
        "fake-token-prefix",
        "fake-token-suffix",
        "synthetic-bytes-key",
    ):
        assert literal not in outlined
    assert "def credential_flow" in outlined
    assert "def test_named_behavior" in outlined
    assert "return rendered" in outlined
