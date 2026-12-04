"""Manual review task routing, transactional creation and origin mapping."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.crypto import blind_index
from app.core.enums import AIStatus, DocumentKind, DocumentStatus, StageType, UserRole
from app.db.tenancy import tenant_scope
from app.external.enums import ExternalService
from app.external.scenario_store import set_override
from app.modules.auth.security import create_access_token
from app.modules.cases.models import BlacklistStatus, CaseStatus, Document, StageResult
from app.modules.cases.service import transition_case_status
from app.modules.decisions.models import Decision
from app.modules.review.models import (
    ReviewAction,
    ReviewNotification,
    ReviewOrigin,
    ReviewResolution,
    ReviewTask,
    ReviewTaskStatus,
)
from app.modules.review.service import backfill_pending_review_tasks, create_review_task
from app.modules.scoring.models import ScoringConfig
from tests.test_step6_pipeline import _seed_case


async def _review_case(session_factory: async_sessionmaker[AsyncSession], bank_id: Any) -> Any:
    case = await _seed_case(session_factory, bank_id, national_id="12345678901234")
    async with session_factory() as session:
        with tenant_scope(bank_id):
            stored = await session.get(type(case), case.id)
            assert stored is not None
            stored.national_id_blind_index = blind_index(stored.national_id)
            stored.full_name = "Private Person"
            stored.address = "Private Address"
            await transition_case_status(session, case.id, CaseStatus.PENDING_MANUAL_REVIEW)
            await session.commit()
    return case


@pytest.mark.parametrize(
    ("stage", "origin"),
    [
        (StageType.ID_RESULT, ReviewOrigin.ID),
        (StageType.BIOMETRIC_RESULT, ReviewOrigin.BIOMETRIC),
        (StageType.BLACKLIST_SCREENING, ReviewOrigin.AUTOMATED),
        (StageType.AUTOMATED_CHECKS_RESULT, ReviewOrigin.AUTOMATED),
    ],
)
async def test_review_origin_is_derived_from_latest_stage(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    stage: StageType,
    origin: ReviewOrigin,
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            session.add(
                StageResult(
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    stage=stage,
                    score=0.0,
                    status=AIStatus.REVIEW,
                    indicators={"outcome.reason_code": "TEST_REVIEW"},
                    attempt_number=1,
                    provider_name="test",
                    provider_version="1",
                    duration_ms=0,
                )
            )
            await session.flush()
            await transition_case_status(session, case.id, CaseStatus.PENDING_MANUAL_REVIEW)
            await session.commit()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            assert task is not None
            assert task.origin is origin
            assert task.reason_codes == ["TEST_REVIEW"]
            stored_case = await session.get(type(case), case.id)
            assert stored_case is not None and stored_case.review_origin == origin.value


async def test_review_task_and_notification_share_transition_transaction(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await transition_case_status(session, case.id, CaseStatus.PENDING_MANUAL_REVIEW)
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ReviewTask)
                    .where(ReviewTask.case_id == case.id)
                )
                == 1
            )
            await session.rollback()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ReviewTask)
                    .where(ReviewTask.case_id == case.id)
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ReviewNotification)
                    .where(ReviewNotification.case_id == case.id)
                )
                == 0
            )


async def test_review_task_creation_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            loaded = await session.get(type(case), case.id)
            assert loaded is not None
            first = await create_review_task(session, loaded)
            second = await create_review_task(session, loaded)
            assert first.id == second.id
            await session.commit()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ReviewTask)
                    .where(ReviewTask.case_id == case.id)
                )
                == 1
            )
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ReviewNotification)
                    .where(ReviewNotification.case_id == case.id)
                )
                == 1
            )


async def test_review_backfill_is_idempotent_for_existing_pending_case(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(type(case), case.id)
            assert stored is not None
            stored.status = CaseStatus.PENDING_MANUAL_REVIEW
            await session.commit()
    async with session_factory() as session:
        assert await backfill_pending_review_tasks(session, seeded["bank_a"]) == 1
        await session.commit()
    async with session_factory() as session:
        assert await backfill_pending_review_tasks(session, seeded["bank_a"]) == 0
        await session.commit()
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            count = await session.scalar(
                select(func.count()).select_from(ReviewTask).where(ReviewTask.case_id == case.id)
            )
            assert count == 1


async def test_reviewer_queue_blinds_pii_searches_by_blind_index_and_hides_other_bank(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case_a = await _review_case(session_factory, seeded["bank_a"])
    case_b = await _review_case(session_factory, seeded["bank_b"])
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    headers = {"Authorization": f"Bearer {token}"}
    response = api_client.get("/review/cases", params={"search": "12345678901234"}, headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert [item["case_id"] for item in body["items"]] == [str(case_a.id)]
    rendered = response.text
    assert "Private Person" not in rendered
    assert "Private Address" not in rendered
    assert "12345678901234" not in rendered
    assert body["items"][0]["national_id"] == "**********1234"
    foreign = api_client.get(f"/review/cases/{case_b.id}", headers=headers)
    assert foreign.status_code == 404


async def test_non_reviewer_role_cannot_use_review_endpoints(
    api_client: Any, seeded: dict[str, Any]
) -> None:
    token = create_access_token(seeded["admin"], UserRole.PLATFORM_ADMIN)
    response = api_client.get("/review/cases", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403


async def test_review_document_content_is_case_scoped_and_has_safe_headers(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    document_store: Any,
) -> None:
    case_a = await _review_case(session_factory, seeded["bank_a"])
    case_b = await _review_case(session_factory, seeded["bank_b"])
    image = b"test jpeg bytes"
    async with session_factory() as session:
        for case, bank_id in ((case_a, seeded["bank_a"]), (case_b, seeded["bank_b"])):
            stored = await document_store.write(bank_id, case.id, image)
            with tenant_scope(bank_id):
                session.add(
                    Document(
                        bank_id=bank_id,
                        case_id=case.id,
                        kind=DocumentKind.ID_FRONT,
                        version=1,
                        attempt_number=1,
                        storage_key=stored.storage_key,
                        key_version=stored.key_version,
                        content_type="image/jpeg",
                        width=300,
                        height=300,
                        size_bytes=len(image),
                        checksum_sha256=hashlib.sha256(image).hexdigest(),
                        is_encrypted=True,
                        status=DocumentStatus.ACTIVE,
                    )
                )
                await session.flush()
        await session.commit()
        with tenant_scope(seeded["bank_a"]):
            doc_a = await session.scalar(select(Document).where(Document.case_id == case_a.id))
        with tenant_scope(seeded["bank_b"]):
            doc_b = await session.scalar(select(Document).where(Document.case_id == case_b.id))
    assert doc_a is not None and doc_b is not None
    token_a = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    token_b = create_access_token(seeded["reviewer_b"], UserRole.BANK_REVIEWER)
    content = api_client.get(
        f"/review/cases/{case_a.id}/documents/{doc_a.id}/content",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert content.status_code == 200
    assert content.content == image
    assert content.headers["cache-control"] == "no-store"
    assert content.headers["x-content-type-options"] == "nosniff"
    assert content.headers["content-type"] == "image/jpeg"
    assert (
        api_client.get(
            f"/review/cases/{case_b.id}/documents/{doc_b.id}/content",
            headers={"Authorization": f"Bearer {token_a}"},
        ).status_code
        == 404
    )
    assert (
        api_client.get(
            f"/review/cases/{case_a.id}/documents/{doc_a.id}/content",
            headers={"Authorization": f"Bearer {token_b}"},
        ).status_code
        == 404
    )


async def test_review_id_approval_resumes_at_generic_biometric_action(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    response = api_client.post(
        f"/review/cases/{case.id}/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": "Reviewed source document and confirmed identity."},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == CaseStatus.ID_VERIFICATION_PASSED.value
    assert response.json()["required_action"] == "START_BIOMETRIC"
    assert "review" not in response.text.lower()


async def test_review_resubmission_is_idempotent_and_does_not_consume_retry(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    headers = {"Authorization": f"Bearer {token}"}
    data = {"group": "id", "justification": "A clearer identity document is required."}
    first = api_client.post(
        f"/review/cases/{case.id}/request-resubmission", headers=headers, json=data
    )
    second = api_client.post(
        f"/review/cases/{case.id}/request-resubmission", headers=headers, json=data
    )
    assert first.status_code == second.status_code == 200
    assert first.json()["required_action"] == "UPLOAD_NEW_ID_IMAGE"
    assert second.json()["idempotent"] is True
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            action_count = await session.scalar(
                select(func.count())
                .select_from(ReviewAction)
                .where(ReviewAction.case_id == case.id)
            )
            assert task is not None and task.status is ReviewTaskStatus.RESOLVED
            assert task.resolution is ReviewResolution.RESUBMISSION_REQUESTED
            assert action_count == 1


async def test_review_rejection_is_signed_manual_and_excludes_justification(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    reviewer_id = seeded["reviewer_a"]
    justification = "The identity evidence does not satisfy policy."
    token = create_access_token(reviewer_id, UserRole.BANK_REVIEWER)
    response = api_client.post(
        f"/review/cases/{case.id}/reject",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": justification},
    )
    assert response.status_code == 200, response.text
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            decision = await session.scalar(select(Decision).where(Decision.case_id == case.id))
            assert decision is not None
            assert decision.signature is not None
            assert decision.source.value == "reviewer"
            assert '"decision_source":"manual"' in str(decision.payload)
            assert justification not in str(decision.payload)
            assert str(reviewer_id) not in str(decision.payload)


async def test_blacklist_exact_match_blocks_approval_and_signs_rejection(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                service=ExternalService.BLACKLIST,
                scenario="id_match",
            )
            await session.commit()
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    response = api_client.post(
        f"/review/cases/{case.id}/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": "The live screen returned an exact national ID match."},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == CaseStatus.REJECTED.value
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(type(case), case.id)
            decision = await session.scalar(select(Decision).where(Decision.case_id == case.id))
            assert stored is not None and stored.blacklist_status == BlacklistStatus.MATCH.value
            assert decision is not None and decision.reason_codes == ["BLACKLIST_MATCH"]
            assert decision.signature is not None


@pytest.mark.parametrize(
    ("scenario", "policy", "expected_status", "expected_blacklist"),
    [
        ("name_match", "reject", 200, BlacklistStatus.MATCH.value),
        ("name_match", "manual_review", 409, BlacklistStatus.MATCH.value),
        ("timeout", "manual_review", 503, BlacklistStatus.UNAVAILABLE.value),
    ],
)
async def test_blacklist_rescreen_name_policy_and_service_failure(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    scenario: str,
    policy: str,
    expected_status: int,
    expected_blacklist: str,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            config = await session.scalar(
                select(ScoringConfig).where(ScoringConfig.bank_id == seeded["bank_a"])
            )
            assert config is not None
            config.external_thresholds = {
                **config.external_thresholds,
                "blacklist_name_only_action": policy,
            }
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                service=ExternalService.BLACKLIST,
                scenario=scenario,
            )
            await session.commit()
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    response = api_client.post(
        f"/review/cases/{case.id}/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": "The current screening outcome was reviewed."},
    )
    assert response.status_code == expected_status, response.text
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(type(case), case.id)
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            assert stored is not None and stored.blacklist_status == expected_blacklist
            if expected_status != 200:
                assert task is not None and task.status is ReviewTaskStatus.OPEN
