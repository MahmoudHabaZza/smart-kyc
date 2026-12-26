from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import mock_bank.app as mock_app
import pytest
from fastapi.testclient import TestClient
from mock_bank.settings import MockBankSettings
from mock_bank.store import MockBankStore
from mock_bank.verifier import JwksCache
from scripts.smoke_flow import _mask_launch_link


@pytest.fixture
def mock_bank_client(
    tmp_path: Path,
) -> Iterator[tuple[TestClient, mock_app.MockBankContext]]:
    database = tmp_path / "mock-bank-launch.sqlite3"
    store = MockBankStore(database)
    store.initialize()
    context = mock_app.MockBankContext(
        settings=MockBankSettings(environment="development", db_path=database),
        store=store,
        jwks=JwksCache("http://keys.example.test/jwks", 300.0, fetcher=lambda: {}),
    )
    mock_app.app.dependency_overrides[mock_app.get_context] = lambda: context
    try:
        with TestClient(mock_app.app) as client:
            yield client, context
    finally:
        mock_app.app.dependency_overrides.clear()


def test_absolute_verification_url_encodes_launch_query() -> None:
    result = mock_app._absolute_verification_url(
        "https://client.example.test/",
        "/client/redeem?token=a%2Bb%2Fc%3D",
    )

    parsed = urlsplit(result)
    assert parsed.scheme == "https"
    assert parsed.netloc == "client.example.test"
    assert parsed.path == "/client/redeem"
    assert parse_qs(parsed.query) == {"token": ["a+b/c="]}


def test_smoke_launch_link_masks_token_after_four_characters() -> None:
    result = _mask_launch_link("http://localhost:3000/client/redeem?token=abcd-secret-value")

    assert result == "http://localhost:3000/client/redeem?token=abcd****"


def test_client_web_url_requires_https_outside_development() -> None:
    settings = MockBankSettings(
        environment="production", client_web_url="http://client.example.test"
    )

    with pytest.raises(ValueError, match="HTTPS"):
        settings.validate()


def test_application_launch_redeems_once_and_token_is_not_logged(
    api_client: TestClient,
    mock_bank_client: tuple[TestClient, mock_app.MockBankContext],
    bank_api_keys: dict[str, Any],
    seeded: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del seeded
    mock_client, old_context = mock_bank_client
    context = replace(
        old_context,
        settings=replace(
            old_context.settings,
            client_web_url="https://client.example.test",
            return_url="https://bank-a.example/return",
        ),
    )
    mock_app.app.dependency_overrides[mock_app.get_context] = lambda: context
    requested = f"web-launch-{uuid4().hex}"
    generated_suffix = uuid4().hex
    expected_reference = f"{requested[:64]}-{generated_suffix}"
    nonce = type("Nonce", (), {"hex": generated_suffix})()
    monkeypatch.setattr(mock_app, "uuid4", lambda: nonce)
    created = api_client.post(
        "/bank/sessions",
        json={
            "client_reference": expected_reference,
            "return_url": "https://bank-a.example/return",
            "language": "en",
        },
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
    )
    assert created.status_code == 200, created.text
    platform_body = created.json()

    async def create_platform_session(
        _context: mock_app.MockBankContext,
        client_reference: str,
        *,
        api_key: str,
        return_url: str,
    ) -> tuple[str, str, str]:
        assert client_reference == expected_reference
        assert api_key == bank_api_keys["a"].reveal()
        assert return_url == "https://bank-a.example/return"
        return (
            platform_body["session_id"],
            platform_body["expires_at"],
            mock_app._absolute_verification_url(
                "https://client.example.test", platform_body["launch_url"]
            ),
        )

    monkeypatch.setattr(mock_app, "_create_platform_session", create_platform_session)
    response = mock_client.post(
        "/applications",
        json={"client_reference": requested, "return_url": "https://bank-a.example/return"},
        headers={"X-Platform-API-Key": bank_api_keys["a"].reveal()},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert {
        "client_reference",
        "application_id",
        "failures_remaining",
        "attempts",
        "created_at",
        "session_id",
        "expires_at",
        "verification_url",
    } == set(body)
    assert body["client_reference"] != requested
    launch = urlsplit(body["verification_url"])
    assert launch.scheme == "https"
    assert launch.netloc == "client.example.test"
    token_values = parse_qs(launch.query).get("token", [])
    assert len(token_values) == 1
    token = token_values[0]

    first = api_client.post("/client/session/redeem", json={"launch_token": token})
    replay = api_client.post("/client/session/redeem", json={"launch_token": token})
    assert first.status_code == 200
    assert first.json()["session_id"] == body["session_id"]
    assert replay.status_code in {400, 401, 409}
    assert token not in caplog.text


@pytest.mark.parametrize("environment", ["development", "testing"])
def test_client_web_url_default_is_localhost(environment: str) -> None:
    settings = MockBankSettings(environment=environment)

    assert settings.client_web_url == "http://localhost:3000"
