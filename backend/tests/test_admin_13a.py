from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from scripts.test_secrets import Secret
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import DecisionOutcome, UserRole
from app.db.tenancy import platform_scope
from app.external.models import MockBlacklistEntry, MockGovRecord
from app.modules.audit.models import AuditLog
from app.modules.auth.security import create_access_token
from app.modules.scoring.engine import evaluate
from app.modules.scoring.models import ScoreEvaluation
from tests.conftest import assert_platform_managed_model


def auth(user_id: uuid.UUID, role: UserRole) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role)}"}


def test_mock_models_are_platform_managed() -> None:
    assert_platform_managed_model(MockGovRecord)
    assert_platform_managed_model(MockBlacklistEntry)


def test_config_role_validation_and_optimistic_version(
    api_client: TestClient, seeded: dict[str, Any]
) -> None:
    url = f"/admin/banks/{seeded['bank_a']}/config"
    admin = auth(seeded["admin"], UserRole.PLATFORM_ADMIN)
    assert api_client.get(url).status_code == 401
    assert api_client.get(url, headers=auth(seeded["auditor"], UserRole.AUDITOR)).status_code == 403
    assert (
        api_client.get(url, headers=auth(seeded["reviewer_a"], UserRole.BANK_REVIEWER)).status_code
        == 403
    )
    get = api_client.get(url, headers=admin)
    assert get.status_code == 200, get.status_code
    body = get.json()
    assert body["version"] == 1
    assert api_client.put(url, headers=admin, json={**body, "extra": 1}).status_code == 422
    invalid = {
        **body,
        "biometric_thresholds": {**body["biometric_thresholds"], "liveness_suspicious_max": 0.95},
    }
    assert (
        api_client.put(url, headers=admin, json=invalid).json()["error"]["code"]
        == "BIOMETRIC_THRESHOLDS_INVALID"
    )
    updated = api_client.put(url, headers=admin, json={**body, "approval_threshold": 0.72})
    assert updated.status_code == 200, updated.status_code
    assert updated.json()["version"] == 2
    assert api_client.put(url, headers=admin, json=body).status_code == 409


async def test_old_score_snapshot_is_immutable_and_new_threshold_changes_result(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    from tests.test_step10_decision import _config, _evidence

    old_eval = evaluate(_evidence(), _config(approval_threshold=0.99))
    new_eval = evaluate(_evidence(), _config(approval_threshold=0.75))
    assert old_eval.outcome is DecisionOutcome.PENDING_MANUAL_REVIEW
    assert new_eval.outcome is DecisionOutcome.VERIFIED
    from tests.test_step6_pipeline import _seed_case

    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as s:
        with platform_scope():
            s.add(
                ScoreEvaluation(
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    outcome=old_eval.outcome,
                    overall_score=old_eval.overall_score,
                    component_scores=old_eval.component_scores,
                    normalized_weights=old_eval.normalized_weights,
                    thresholds=old_eval.thresholds,
                    reason_codes=list(old_eval.reason_codes),
                    risk_indicators=list(old_eval.risk_indicators),
                    engine_version="1.0",
                )
            )
            await s.commit()
    url = f"/admin/banks/{seeded['bank_a']}/config"
    admin = auth(seeded["admin"], UserRole.PLATFORM_ADMIN)
    config = api_client.get(url, headers=admin).json()
    assert (
        api_client.put(url, headers=admin, json={**config, "approval_threshold": 0.75}).status_code
        == 200
    )
    async with session_factory() as s:
        with platform_scope():
            stored = await s.scalar(
                select(ScoreEvaluation).where(ScoreEvaluation.case_id == case.id)
            )
            log = await s.scalar(select(AuditLog).where(AuditLog.action == "admin_config_updated"))
    assert stored is not None and stored.thresholds == old_eval.thresholds
    assert log is not None and set(log.event_metadata) == {
        "changed_keys",
        "old_config_sha256",
        "new_config_sha256",
    }


def test_mock_guard_and_metadata_has_no_person_fields(
    monkeypatch: pytest.MonkeyPatch,
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    import app.modules.admin.mock as mock_api

    admin = auth(seeded["admin"], UserRole.PLATFORM_ADMIN)
    model = mock_api.get_settings()
    monkeypatch.setattr(
        mock_api,
        "get_settings",
        lambda: model.model_copy(
            update={"environment": "production", "allow_mock_data_in_nondev": False}
        ),
    )
    payload = {
        "national_id": "000000000091",
        "full_name": "FAKE SUBJECT",
        "date_of_birth": "1990-01-01",
        "gender": "female",
        "registered_address": "FAKE ADDRESS",
    }
    assert (
        api_client.post("/admin/mock/gov-records", headers=admin, json=payload).status_code == 403
    )
    assert (
        api_client.post(
            "/admin/mock/gov-records",
            headers=auth(seeded["auditor"], UserRole.AUDITOR),
            json=payload,
        ).status_code
        == 403
    )
    monkeypatch.setattr(
        mock_api,
        "get_settings",
        lambda: model.model_copy(
            update={"environment": "production", "allow_mock_data_in_nondev": True}
        ),
    )
    created = api_client.post("/admin/mock/gov-records", headers=admin, json=payload)
    assert created.status_code == 201, created.status_code
    row_id = created.json()["id"]
    import asyncio

    async def inspect() -> None:
        async with session_factory() as s:
            with platform_scope():
                log = await s.scalar(select(AuditLog).where(AuditLog.target_id == str(row_id)))
                assert log is not None and log.event_metadata == {}
        updated_payload = {**payload, "full_name": "FAKE UPDATED SUBJECT"}
        assert (
            api_client.put(
                f"/admin/mock/gov-records/{row_id}", headers=admin, json=updated_payload
            ).status_code
            == 200
        )
        assert (
            api_client.delete(f"/admin/mock/gov-records/{row_id}", headers=admin).status_code == 204
        )
        blacklist = {
            "national_id": "000000000092",
            "full_name": "FAKE LIST ENTRY",
            "list_type": "criminal",
            "notes": "FAKE ONLY",
        }
        created_blacklist = api_client.post(
            "/admin/mock/blacklist-entries", headers=admin, json=blacklist
        )
        assert created_blacklist.status_code == 201
        blacklist_id = created_blacklist.json()["id"]
        assert (
            api_client.put(
                f"/admin/mock/blacklist-entries/{blacklist_id}", headers=admin, json=blacklist
            ).status_code
            == 200
        )
        assert (
            api_client.delete(
                f"/admin/mock/blacklist-entries/{blacklist_id}", headers=admin
            ).status_code
            == 204
        )

    asyncio.run(inspect())


async def test_stats_access_and_empty_range(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    admin = auth(seeded["admin"], UserRole.PLATFORM_ADMIN)
    auditor = auth(seeded["auditor"], UserRole.AUDITOR)
    reviewer = auth(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    assert api_client.get("/admin/stats").status_code == 401
    assert api_client.get("/admin/stats", headers=reviewer).status_code == 403
    result = api_client.get("/admin/stats?from=2999-01-01T00:00:00Z", headers=admin)
    assert result.status_code == 200, result.status_code
    assert result.json()["cases_by_status"] == {}
    assert api_client.get("/admin/stats", headers=auditor).status_code == 200
    from tests.test_step6_pipeline import _seed_case

    await _seed_case(session_factory, seeded["bank_a"], national_id="10000000000001")
    await _seed_case(session_factory, seeded["bank_b"], national_id="10000000000002")
    bank_a = api_client.get(f"/admin/stats?bank_id={seeded['bank_a']}", headers=admin)
    bank_b = api_client.get(f"/admin/stats?bank_id={seeded['bank_b']}", headers=admin)
    assert bank_a.status_code == bank_b.status_code == 200
    assert sum(bank_a.json()["cases_by_status"].values()) == 1
    assert sum(bank_b.json()["cases_by_status"].values()) == 1


def test_routes_have_auth_or_explicit_public_allowlist(api_client: TestClient) -> None:
    from fastapi.routing import APIRoute

    from app.main import app

    public = {
        ("GET", "/health"),
        ("POST", "/auth/login"),
        ("GET", "/.well-known/ekyc-keys"),
        ("GET", "/client/consent-notice"),
        ("POST", "/client/session/redeem"),
    }
    protected = []

    def collect(router: Any) -> None:
        for route in getattr(router, "routes", []):
            nested = getattr(route, "original_router", None)
            if nested is not None:
                collect(nested)
            elif isinstance(route, APIRoute):
                calls = []

                def visit(deps: list[Any], calls: list[bool] = calls) -> None:
                    for dep in deps:
                        call = dep.call
                        if call is not None:
                            module = getattr(call, "__module__", "")
                            calls.append(
                                module.startswith(
                                    (
                                        "app.modules.auth.deps",
                                        "app.modules.banks.deps",
                                        "app.modules.client.deps",
                                    )
                                )
                            )
                        visit(dep.dependencies, calls)

                visit(route.dependant.dependencies)
                if any(calls):
                    protected.append((route.name, route.methods or set()))

    collect(app.router)
    groups = {x: [] for x in ("public", "client", "bank", "reviewer", "admin", "auditor")}
    missing = []
    for path, item in app.openapi()["paths"].items():
        for method, operation in item.items():
            method = method.upper()
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            key = (method, path)
            opid = operation.get("operationId", "")
            has_auth = any(
                method in methods and opid.startswith(name + "_") for name, methods in protected
            )
            if path == "/auth/me":
                if not has_auth:
                    missing.append(key)
                for audience in ("admin", "reviewer", "auditor"):
                    groups[audience].append(f"{method} {path} (shared platform identity)")
                continue
            if path.startswith("/admin/stats") or path.startswith("/audit"):
                aud = "auditor"
            elif path.startswith("/admin"):
                aud = "admin"
            elif path.startswith("/review"):
                aud = "reviewer"
            elif path.startswith("/bank") or path.startswith("/decisions"):
                aud = "bank"
            elif path.startswith("/client") and key not in public:
                aud = "client"
            else:
                aud = "public"
            groups[aud].append(f"{method} {path}")
            if key not in public and not has_auth:
                missing.append(key)
    print(json.dumps({k: sorted(v) for k, v in groups.items()}, sort_keys=True))
    assert not missing, missing


def test_security_headers_and_authenticated_cache_policy(
    api_client: TestClient, seeded: dict[str, Any], bank_api_keys: dict[str, str]
) -> None:
    health = api_client.get("/health")
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert health.headers.get("x-frame-options") == "DENY"
    assert health.headers.get("referrer-policy") == "no-referrer"
    admin = auth(seeded["admin"], UserRole.PLATFORM_ADMIN)
    result = api_client.get("/admin/stats", headers=admin)
    assert result.status_code == 200
    assert result.headers.get("cache-control") == "no-store"
    bank_result = api_client.get(
        f"/bank/sessions/{uuid.uuid4()}/decision",
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
    )
    assert bank_result.status_code == 404
    assert bank_result.headers.get("cache-control") == "no-store"


def test_wildcard_cors_is_rejected_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_hardening import _import_app_in_clean_process

    result = _import_app_in_clean_process(CORS_ALLOWED_ORIGINS='["*"]')
    assert result.returncode != 0


def test_admin_auditor_route_role_matrix_is_generated_from_inventory(
    api_client: TestClient,
    seeded: dict[str, Any],
    bank_api_keys: dict[str, str],
) -> None:
    """Every admin/auditor route rejects anonymous and disallowed principals."""
    from app.main import app

    admin = auth(seeded["admin"], UserRole.PLATFORM_ADMIN)
    auditor = auth(seeded["auditor"], UserRole.AUDITOR)
    reviewer = auth(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    bank_id = str(seeded["bank_a"])
    launch = api_client.post(
        "/bank/sessions",
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
        json={
            "client_reference": f"role-matrix-{uuid.uuid4().hex}",
            "return_url": "https://bank-a.example/return",
        },
    )
    assert launch.status_code == 200
    client_token = api_client.post(
        "/client/session/redeem", json={"launch_token": launch.json()["launch_token"]}
    ).json()["access_token"]

    paths: list[tuple[str, str]] = []
    for path, operations in app.openapi()["paths"].items():
        if path == "/auth/me" or path.startswith("/admin") or path.startswith("/audit"):
            for method in operations:
                paths.append((method.upper(), path))
    paths.sort()
    assert len(paths) >= 25

    config = api_client.get(f"/admin/banks/{bank_id}/config", headers=admin).json()
    bodies: dict[str, dict[str, Any]] = {
        "POST /admin/banks": {
            "name": f"Matrix Bank {uuid.uuid4().hex[:8]}",
            "code": f"M{uuid.uuid4().hex[:8]}",
            "allowed_redirect_urls": ["https://bank-a.example/return"],
            "default_language": "en",
        },
        "POST /admin/banks/{bank_id}/keys": {"label": "matrix"},
        "POST /admin/users": {
            "email": f"matrix-{uuid.uuid4().hex[:8]}@example.invalid",
            "full_name": "Matrix Reviewer",
            "password": Secret("Matrix-Test-Password-2026!").reveal(),
            "role": "bank_reviewer",
            "bank_id": bank_id,
        },
        "PUT /admin/banks/{bank_id}/config": config,
        "POST /admin/mock/gov-records": {
            "national_id": "88000000000001",
            "full_name": "FAKE MATRIX PERSON",
            "date_of_birth": "1990-01-01",
            "gender": "female",
        },
        "POST /admin/mock/blacklist-entries": {
            "national_id": "88000000000002",
            "full_name": "FAKE MATRIX ENTRY",
            "list_type": "sanctions",
        },
    }
    bodies["PATCH /admin/banks/{bank_id}"] = {"default_language": "en"}
    bodies["PUT /admin/users/{user_id}/password"] = {
        "password": Secret("Matrix-Reset-Password-2026!").reveal()
    }

    def concrete(path: str) -> str:
        return (
            path.replace("{bank_id}", bank_id)
            .replace("{user_id}", str(uuid.uuid4()))
            .replace("{key_id}", str(uuid.uuid4()))
            .replace("{row_id}", str(uuid.uuid4()))
        )

    matrix_rows: list[dict[str, str]] = []
    for method, template in paths:
        path = concrete(template)
        key = f"{method} {template}"
        body = bodies.get(key)
        request_kwargs = {"json": body} if body is not None else {}
        anonymous = api_client.request(method, path, **request_kwargs)
        assert anonymous.status_code == 401, (
            f"anonymous {method} {template}: {anonymous.status_code}"
        )

        if template == "/auth/me":
            allowed = {"admin", "auditor", "reviewer"}
        elif template.startswith("/audit") or template == "/admin/stats":
            allowed = {"admin", "auditor"}
        else:
            allowed = {"admin"}
        matrix_rows.append(
            {
                "endpoint": f"{method} {template}",
                "allowed": ",".join(sorted(allowed)),
                "denied": ",".join(
                    [
                        "anonymous",
                        *sorted(
                            {"client", "bank_api_key", "reviewer", "auditor", "admin"} - allowed
                        ),
                    ]
                ),
            }
        )
        credentials = {
            "client": {"Authorization": f"Bearer {client_token}"},
            "bank_api_key": {"X-API-Key": bank_api_keys["a"].reveal()},
            "reviewer": reviewer,
            "auditor": auditor,
            "admin": admin,
        }
        for role, headers in credentials.items():
            response = api_client.request(method, path, headers=headers, **request_kwargs)
            if role in allowed:
                assert response.status_code not in {401, 403}, (
                    f"allowed {role} {method} {template}: {response.status_code}"
                )
            else:
                assert response.status_code == 403, (
                    f"denied {role} {method} {template}: {response.status_code}"
                )
    print(json.dumps({"admin_auditor_role_matrix": matrix_rows}, sort_keys=True))
