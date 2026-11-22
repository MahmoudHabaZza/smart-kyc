"""Tests for the health endpoint and the global error envelope."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import __version__
from app.core.errors import ErrorCode
from app.core.health import ComponentHealth, ComponentStatus, database_health
from app.main import app


def test_health_returns_ok_when_all_dependencies_are_up(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "ok"
    assert body["checks"]["database"]["latency_ms"] >= 0


def test_health_returns_503_and_stable_code_when_database_is_down(client: TestClient) -> None:
    app.dependency_overrides[database_health] = lambda: ComponentHealth(
        status=ComponentStatus.ERROR,
        latency_ms=12.5,
        detail="connection refused",
    )

    response = client.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == ErrorCode.SERVICE_UNAVAILABLE.value
    assert body["error"]["details"]["unhealthy"] == ["database"]


def test_unknown_route_uses_the_same_error_envelope(client: TestClient) -> None:
    response = client.get("/route-that-does-not-exist")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == ErrorCode.NOT_FOUND.value
