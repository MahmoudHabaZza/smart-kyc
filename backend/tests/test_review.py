"""Manual review task routing, transactional creation and origin mapping."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.crypto import blind_index
from app.core.disclosure import assert_no_internal_automated_terms
from app.core.enums import (
    AIStatus,
    DecisionOutcome,
    DocumentKind,
    DocumentStatus,
    RetryStage,
    StageType,
    UserRole,
)
from app.core.errors import AppError
from app.db.tenancy import tenant_scope
from app.external.enums import ExternalService
from app.external.scenario_store import set_override
from app.modules.audit.models import AuditLog
from app.modules.auth.security import create_access_token
from app.modules.cases.models import (
    BlacklistStatus,
    CaseStageAttempt,
    CaseStatus,
    Document,
    StageResult,
    VerificationCase,
)
from app.modules.cases.service import transition_case_status
from app.modules.client.security import create_client_token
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
        (StageType.FORGERY_DETECTION, ReviewOrigin.ID),
        (StageType.BIOMETRIC_RESULT, ReviewOrigin.BIOMETRIC),
        (StageType.BLACKLIST_SCREENING, ReviewOrigin.AUTOMATED),
        (StageType.GOVERNMENT_CHECK, ReviewOrigin.AUTOMATED),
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


async def test_bank_reviewers_cannot_read_foreign_notifications_or_history(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case_b = await _review_case(session_factory, seeded["bank_b"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_b"]):
            notification_id = await session.scalar(
                select(ReviewNotification.id).where(ReviewNotification.case_id == case_b.id)
            )
    assert notification_id is not None

    token_b = create_access_token(seeded["reviewer_b"], UserRole.BANK_REVIEWER)
    reject = api_client.post(
        f"/review/cases/{case_b.id}/reject",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"justification": "Bank B reviewer rejected the evidence."},
    )
    assert reject.status_code == 200, reject.text

    token_a = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    headers_a = {"Authorization": f"Bearer {token_a}"}
    foreign_read = api_client.post(
        f"/review/notifications/{notification_id}/read", headers=headers_a
    )
    assert foreign_read.status_code == 404
    assert api_client.get("/review/notifications", headers=headers_a).json() == {"items": []}
    assert api_client.get("/review/my-decisions", headers=headers_a).json()["items"] == []

    own_history = api_client.get(
        "/review/my-decisions", headers={"Authorization": f"Bearer {token_b}"}
    ).json()["items"]
    assert len(own_history) == 1
    assert own_history[0]["case_id"] == str(case_b.id)


async def test_concurrent_reviewers_exactly_one_action_wins(
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    sqlite_shared_connection = asyncio.Lock()

    async def act(reviewer_id: Any, action: str) -> str:
        await sqlite_shared_connection.acquire()
        async with session_factory() as session:
            try:
                from app.modules.review.actions import perform_review_action

                await perform_review_action(
                    session,
                    bank_id=seeded["bank_a"],
                    case_id=case.id,
                    reviewer_id=reviewer_id,
                    action=action,
                    justification=f"Concurrent reviewer {action} action is authorized.",
                )
                await session.commit()
                return "won"
            except AppError as exc:
                await session.rollback()
                assert exc.status_code == 409
                return "conflict"
            finally:
                sqlite_shared_connection.release()

    outcomes = await asyncio.gather(
        act(seeded["reviewer_a"], "approve"),
        act(seeded["reviewer_b"], "reject"),
    )
    assert sorted(outcomes) == ["conflict", "won"]
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            actions = list(
                (
                    await session.scalars(
                        select(ReviewAction).where(ReviewAction.case_id == case.id)
                    )
                ).all()
            )
    assert task is not None and task.status is ReviewTaskStatus.RESOLVED
    assert len(actions) == 1


async def test_review_id_approval_resumes_at_generic_biometric_action(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    dispatched: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        "app.modules.client.document_upload.dispatch_id_verification",
        lambda *args: dispatched.append(args),
    )
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    response = api_client.post(
        f"/review/cases/{case.id}/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": "Reviewed source document and confirmed identity."},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == CaseStatus.ID_VERIFICATION_IN_PROGRESS.value
    assert response.json()["required_action"] == "WAIT"
    assert dispatched == [(seeded["bank_a"], case.id, StageType.PORTRAIT_EXTRACTION.value)]
    assert "review" not in response.text.lower()


@pytest.mark.parametrize("review_origin", [None, ReviewOrigin.ID.value])
async def test_start_biometric_action_is_not_exposed_for_non_review_id_pass(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    review_origin: str | None,
) -> None:
    """Biometric start is a generic client action; review origin must not leak."""
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(VerificationCase, case.id)
            assert stored is not None
            stored.status = CaseStatus.ID_VERIFICATION_PASSED
            stored.review_origin = review_origin
            await session.commit()

    response = api_client.get(
        "/client/session",
        headers={"Authorization": f"Bearer {create_client_token(case.session_id)}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Invariant: an active session at biometric_start exposes only the generic
    # START_BIOMETRIC action, regardless of whether the case passed through
    # review. It must not expose review origin/reason codes or review outcome.
    assert body["session_status"] == "linked_to_case"
    assert body["current_step"] == "biometric_start"
    assert body["case_status"] == CaseStatus.ID_VERIFICATION_PASSED.value
    assert body["required_action"] == "START_BIOMETRIC"
    assert body["verification_outcome"] == "NONE"
    assert_no_internal_automated_terms(body)
    assert "review_origin" not in body
    assert "review_reason_codes" not in body
    assert "review" not in response.text.lower()


@pytest.mark.parametrize(
    ("action", "payload", "required_action", "verification_outcome"),
    [
        (
            "approve",
            {"justification": "Reviewed the submitted identity evidence."},
            "WAIT",
            "NONE",
        ),
        (
            "reject",
            {"justification": "Evidence did not meet the review policy."},
            "NONE",
            "VERIFICATION_REJECTED",
        ),
        (
            "request-resubmission",
            {"group": "id", "justification": "A clearer identity image is needed."},
            "UPLOAD_NEW_ID_IMAGE",
            "NONE",
        ),
    ],
)
async def test_client_progress_stays_generic_after_each_review_action(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    action: str,
    payload: dict[str, str],
    required_action: str,
    verification_outcome: str,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    reviewer_headers = {
        "Authorization": "Bearer "
        + create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    }
    review_response = api_client.post(
        f"/review/cases/{case.id}/{action}", headers=reviewer_headers, json=payload
    )
    assert review_response.status_code == 200, review_response.text

    client_response = api_client.get(
        "/client/session",
        headers={"Authorization": f"Bearer {create_client_token(case.session_id)}"},
    )
    assert client_response.status_code == 200, client_response.text
    body = client_response.json()
    assert body["required_action"] == required_action
    assert body["verification_outcome"] == verification_outcome
    assert_no_internal_automated_terms(body)
    rendered = client_response.text.lower()
    assert "review_reason_codes" not in rendered
    assert "test_review" not in rendered
    assert "manual_rejection" not in rendered


@pytest.mark.parametrize(
    ("group", "required_action"),
    [("id", "UPLOAD_NEW_ID_IMAGE"), ("biometric", "CAPTURE_NEW_SELFIE")],
)
async def test_review_resubmission_is_idempotent_and_does_not_consume_retry(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    group: str,
    required_action: str,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    expected = {stage: index + 1 for index, stage in enumerate(RetryStage)}
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            session.add_all(
                CaseStageAttempt(
                    bank_id=seeded["bank_a"], case_id=case.id, stage=stage, attempts=count
                )
                for stage, count in expected.items()
            )
            await session.commit()

    async def counters() -> dict[RetryStage, int]:
        async with session_factory() as session:
            with tenant_scope(seeded["bank_a"]):
                rows = await session.scalars(
                    select(CaseStageAttempt).where(CaseStageAttempt.case_id == case.id)
                )
                return {row.stage: row.attempts for row in rows}

    assert await counters() == expected
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    headers = {"Authorization": f"Bearer {token}"}
    data = {"group": group, "justification": "Clearer verification evidence is required."}
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    capsys.readouterr()
    first = api_client.post(
        f"/review/cases/{case.id}/request-resubmission", headers=headers, json=data
    )
    assert first.status_code == 200
    assert first.json()["required_action"] == required_action
    assert await counters() == expected
    second = api_client.post(
        f"/review/cases/{case.id}/request-resubmission", headers=headers, json=data
    )
    assert second.status_code == 200
    assert second.json()["idempotent"] is True
    assert await counters() == expected
    captured = capsys.readouterr()
    assert data["justification"] not in caplog.text + captured.out + captured.err
    history = api_client.get("/review/my-decisions", headers=headers)
    assert history.status_code == 200
    assert len(history.json()["items"]) == 1
    assert history.json()["items"][0]["justification"] == data["justification"]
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
            audit_rows = list(
                (
                    await session.scalars(
                        select(AuditLog).where(AuditLog.bank_id == seeded["bank_a"])
                    )
                ).all()
            )
            assert any(row.action == "review_resubmission_requested" for row in audit_rows)
            assert all(data["justification"] not in str(row.event_metadata) for row in audit_rows)


@pytest.mark.parametrize("action", ["approve", "reject"])
async def test_review_rejection_is_signed_manual_and_excludes_justification(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    action: str,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(VerificationCase, case.id)
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            assert stored is not None and task is not None
            stored.review_origin = ReviewOrigin.AUTOMATED.value
            task.origin = ReviewOrigin.AUTOMATED
            stored.blacklist_status = BlacklistStatus.MATCH.value
            await set_override(
                session,
                bank_id=seeded["bank_a"],
                case_id=case.id,
                service=ExternalService.BLACKLIST,
                scenario="clear",
            )
            await session.commit()
    reviewer_id = seeded["reviewer_a"]
    justification = "The identity evidence does not satisfy policy."
    token = create_access_token(reviewer_id, UserRole.BANK_REVIEWER)
    headers = {"Authorization": f"Bearer {token}"}
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    capsys.readouterr()
    response = api_client.post(
        f"/review/cases/{case.id}/{action}",
        headers=headers,
        json={"justification": justification},
    )
    assert response.status_code == 200, response.text
    captured = capsys.readouterr()
    assert justification not in caplog.text
    assert justification not in captured.out
    assert justification not in captured.err
    history = api_client.get("/review/my-decisions", headers=headers)
    assert history.status_code == 200
    assert len(history.json()["items"]) == 1
    assert history.json()["items"][0]["justification"] == justification
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            decision = await session.scalar(select(Decision).where(Decision.case_id == case.id))
            assert decision is not None
            assert decision.signature is not None
            assert decision.decision is (
                DecisionOutcome.VERIFIED if action == "approve" else DecisionOutcome.REJECTED
            )
            assert decision.source.value == "reviewer"
            assert '"decision_source":"manual"' in str(decision.payload)
            assert justification not in str(decision.payload)
            assert str(reviewer_id) not in str(decision.payload)
            stored = await session.get(VerificationCase, case.id)
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            assert stored is not None and task is not None
            assert task.status is ReviewTaskStatus.RESOLVED
            if action == "approve":
                assert stored.blacklist_status == BlacklistStatus.CLEAR.value
                assert stored.status is CaseStatus.VERIFIED
                assert task.resolution is ReviewResolution.APPROVED
            audit_rows = list(
                (
                    await session.scalars(
                        select(AuditLog).where(AuditLog.bank_id == seeded["bank_a"])
                    )
                ).all()
            )
            audit_action = "review_case_approved" if action == "approve" else "review_case_rejected"
            assert any(row.action == audit_action for row in audit_rows)
            assert all(justification not in str(row.event_metadata) for row in audit_rows)


async def test_blacklist_exact_match_blocks_approval_and_signs_rejection(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(VerificationCase, case.id)
            assert stored is not None
            stored.blacklist_status = BlacklistStatus.CLEAR.value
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
            assert decision.decision is DecisionOutcome.REJECTED
            assert decision.signature is not None


@pytest.mark.parametrize(
    ("scenario", "policy", "expected_status", "expected_blacklist"),
    [
        ("name_match", "reject", 200, BlacklistStatus.MATCH.value),
        ("name_match", "manual_review", 409, BlacklistStatus.MATCH.value),
        ("timeout", "manual_review", 503, BlacklistStatus.UNAVAILABLE.value),
        ("error", "manual_review", 503, BlacklistStatus.UNAVAILABLE.value),
        ("invalid_response", "manual_review", 503, BlacklistStatus.UNAVAILABLE.value),
    ],
)
async def test_blacklist_rescreen_name_policy_and_service_failure(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    scenario: str,
    policy: str,
    expected_status: int,
    expected_blacklist: str,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(VerificationCase, case.id)
            assert stored is not None
            stored.blacklist_status = BlacklistStatus.CLEAR.value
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
    justification = "The current screening outcome was reviewed."
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    capsys.readouterr()
    response = api_client.post(
        f"/review/cases/{case.id}/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": justification},
    )
    assert response.status_code == expected_status, response.text
    captured = capsys.readouterr()
    logs = caplog.text + captured.out + captured.err
    assert justification not in logs
    if expected_status == 503:
        assert "external.invocation_error" in logs
        assert response.json()["error"]["code"] == "REVIEW_APPROVAL_RESCREEN_FAILED"
    elif expected_status == 409:
        assert response.json()["error"]["code"] == "REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR"
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(type(case), case.id)
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            decision = await session.scalar(select(Decision).where(Decision.case_id == case.id))
            actions = list(
                (
                    await session.scalars(
                        select(ReviewAction).where(ReviewAction.case_id == case.id)
                    )
                ).all()
            )
            audit_rows = list(
                (
                    await session.scalars(
                        select(AuditLog).where(AuditLog.bank_id == seeded["bank_a"])
                    )
                ).all()
            )
            assert all(justification not in str(row.event_metadata) for row in audit_rows)
            assert stored is not None and stored.blacklist_status == expected_blacklist
            if expected_status != 200:
                assert stored.status is CaseStatus.PENDING_MANUAL_REVIEW
                assert task is not None and task.status is ReviewTaskStatus.OPEN
                assert decision is None
                assert actions == []
            else:
                assert stored.status is CaseStatus.REJECTED
                assert task is not None and task.resolution is ReviewResolution.REJECTED
                assert decision is not None and decision.decision is DecisionOutcome.REJECTED
                assert decision.signature is not None


async def test_blacklist_rescreen_exception_refuses_approval(
    api_client: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = await _review_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(VerificationCase, case.id)
            assert stored is not None
            stored.blacklist_status = BlacklistStatus.CLEAR.value
            await session.commit()

    async def fail_invocation(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Unexpected screening failure")

    monkeypatch.setattr("app.modules.review.actions.invoke_external", fail_invocation)
    token = create_access_token(seeded["reviewer_a"], UserRole.BANK_REVIEWER)
    response = api_client.post(
        f"/review/cases/{case.id}/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"justification": "The current screening outcome was reviewed."},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "REVIEW_APPROVAL_RESCREEN_FAILED"
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            stored = await session.get(VerificationCase, case.id)
            task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case.id))
            decision = await session.scalar(select(Decision).where(Decision.case_id == case.id))
            action = await session.scalar(
                select(ReviewAction).where(ReviewAction.case_id == case.id)
            )
            audit = await session.scalar(
                select(AuditLog).where(
                    AuditLog.target_id == str(case.id),
                    AuditLog.action == "review_approval_rescreen_failed",
                )
            )
            assert stored is not None and stored.status is CaseStatus.PENDING_MANUAL_REVIEW
            assert task is not None and task.status is ReviewTaskStatus.OPEN
            assert decision is None and action is None
            assert audit is not None
