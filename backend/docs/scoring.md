# Step 10 scoring and decision engine

This document is the internal contract for the deterministic scoring engine, its
configuration and its persisted evidence. It is not a client contract: the
client sees only the generic values described in `docs/flow-mapping.md`.

The engine in `app/modules/scoring/engine.py` is pure. It performs no I/O, does
not import a case model, and never receives PII, image bytes, provider payloads
or a database session. The task adapter (`app/workers/tasks.py`) selects the
latest persisted, PII-free stage telemetry and passes only `Evidence` to
`evaluate()`. Given the same evidence and configuration, the result is always
identical; `ENGINE_VERSION` is `1.0`.

## What is in scope

- A real post-commit handoff from the clean Step 9 result to `run_decision` on
  the `default` queue.
- Six weighted components, hard gate re-checks, component floors, fixed risk
  labels and a stable approval threshold.
- One immutable `score_evaluations` row per decided case and one unsigned
  `Decision` row **only** for `VERIFIED`.
- Fail-safe routing to `PENDING_MANUAL_REVIEW` for every non-verified path,
  including bad configuration and unexpected engine errors.

Not in scope: score-based rejection, signing, bank callbacks/redirects,
reviewer APIs, `RESUBMISSION_REQUIRED` from the engine, auto-approval on error,
and any client-visible score, reason, indicator, weight or threshold.

## Dispatch, locking and idempotence

1. `automated_checks_result_stage` queues `enqueue_decision(case.id)` through
   `queue_after_commit`; the automated-checks transaction is already durable.
2. `enqueue_decision` publishes only the opaque `case_id` string to
   `run_decision.apply_async(..., queue="default")`. No bank id is trusted from
   the caller: `case_scope_from_case(..., for_update=True)` resolves the tenant
   from the persisted case row and locks it with `SELECT ... FOR UPDATE`.
3. The task accepts only `AUTOMATED_CHECKS_PASSED` and `DECISION_IN_PROGRESS`.
   Final statuses (`VERIFIED`, `PENDING_MANUAL_REVIEW`, `REJECTED`) are no-ops,
   and any other status is logged and skipped. A first accepted delivery moves
   the case to `DECISION_IN_PROGRESS`, audits `DECISION_STARTED` and persists the
   configuration-derived evaluation.
4. An existing `score_evaluations` row is reused instead of being recomputed, so
   redelivery does not create a second breakdown or a second `Decision`.
5. `DECISION_IN_PROGRESS` is in `_REDISPATCHABLE_STATUSES`; the stuck-case
   watchdog uses `dispatch_decision(case_id)` for a lost decision dispatch.
6. `run_decision` catches unexpected exceptions, logs `decision.engine_failure`
   and calls `_finalize_decision_failure`, which stores an
   `AI_PROCESSING_FAILURE` evaluation and routes to manual review. It never
   approves on error.

## Configuration

Configuration is tenant-owned in `scoring_configs`, seeded for every new bank by
`create_bank` and migration `a6d9f1c3b7e2`. The engine reads only:

| Key | Default | Rule |
| --- | --- | --- |
| `weights` | image_quality `0.15`, ocr_confidence `0.15`, data_consistency `0.15`, forgery_authenticity `0.15`, liveness `0.20`, face_match `0.20` | Exactly the six component keys; numeric values in `[0, 1]`; total must be positive |
| `approval_threshold` | `0.80` | Numeric value in `[0, 1]`; `overall < threshold` routes to manual review |
| `decision_thresholds` | `{"component_floors": {...}}` | No other top-level keys; floors use exactly the six component keys with numeric values in `[0, 1]` |

Weights are **normalised to sum to exactly 1.0**, not required to already sum to
1.0. This is a deliberate Step 10 decision: a bank can change relative
priorities safely. Six-decimal rounding can leave a tiny residual, which is
assigned to the last component so the persisted snapshot always sums to 1.0.
Missing keys, extra keys, booleans, non-numeric values, out-of-range values or
an all-zero weight map raise `SCORING_CONFIG_INVALID` and route to manual review.
There is no silent fallback to defaults.

Component floors default to image_quality `0.70`, ocr_confidence `0.70`,
data_consistency `0.70`, forgery_authenticity `0.70`, liveness `0.80` and
face_match `0.80`. They are independent of the Step 7 ID gates and Step 8
biometric gates: a stage can pass its own gate yet still be too weak for an
unattended decision. `hard_rules`, `id_thresholds` and `external_thresholds`
remain prior-stage configuration and are not read by the scoring engine.

## Components and evidence

The adapter takes the latest row for each relevant `StageType` (ordered by
`created_at` then `attempt_number`) and keeps only `AIStatus.PASS` rows. Each
component is the mean of its available passing stage scores, rounded to six
decimals. Higher is always better; forgery telemetry is inverted from a risk
score to authenticity via `authenticity_indicators.value`, or `1 - score` when
that indicator is absent.

| Component | Persisted stage(s) |
| --- | --- |
| `image_quality` | `image_quality`, `selfie_quality` |
| `ocr_confidence` | `ocr_extraction`, `ocr` |
| `data_consistency` | `data_comparison`, `data_match` |
| `forgery_authenticity` | `forgery_detection`, `forgery` |
| `liveness` | `liveness` |
| `face_match` | `face_match` |

Historical stage labels are accepted for older rows and are never renamed. If
any component has no passing evidence, the case is incomplete for scoring and
routes to manual review.

## Rule order and reason codes

Rules are applied in this fixed order. The first matching rule wins, so the
reason code is deterministic.

| Order | Condition | Reason code | Result |
| --- | --- | --- | --- |
| 1 | `blacklist_status != clear` or `government_status != match` | `GATE_NOT_CLEAR` | Manual review; Step 9 gates are re-checked inside the engine |
| 2 | Any component has no passing evidence | `SCORING_EVIDENCE_INCOMPLETE` | Manual review; `thresholds.missing_components` names them |
| 3 | Any component score is below its floor | `SCORING_COMPONENT_FLOOR_FAILED` | Manual review; `thresholds.failed_floors` records each floor |
| 4 | A fixed residual risk label is present | `SCORING_RISK_INDICATOR_DETECTED` | Manual review; `risk_indicators` names the labels |
| 5 | `overall < approval_threshold` | `LOW_OVERALL_SCORE` | Manual review |
| 6 | All checks above pass | none | `VERIFIED` |

Every non-verified rule returns `DecisionOutcome.PENDING_MANUAL_REVIEW`. A score
never rejects an applicant. Risk labels are fixed and PII-free:
`image_quality_risk` (a failed indicator on a passing quality row),
`forgery_risk` (elevated tampering indicators or authenticity below `0.5`),
`liveness_risk` (`spoof_attempt`, `screen_replay`, `mask` or liveness below
`0.8`) and `face_match_risk` (`face_presence`, `face_detection`, `pose` or face
match below `0.8`).

Configuration problems produce `SCORING_CONFIG_INVALID`; unexpected task errors
produce `AI_PROCESSING_FAILURE`. Both are stable codes and both route to manual
review.

## Persistence and audit

`score_evaluations` is tenant-scoped, has one row per case
(`uq_score_evaluations_case_id`), and stores only outcome, overall and component
scores, normalised weights, a threshold snapshot, reason codes, risk indicators
and `engine_version`. It contains no PII and is written once. A `Decision` is
created only when the outcome is `VERIFIED`: it is unsigned, has
`source=automated`, and keeps the breakdown in the internal `breakdown` column.
A VERIFIED case also moves its linked session to `SessionStatus.COMPLETED` and
queues `enqueue_decision_delivery(case_id)` after commit; that hook is still
log-only because signing and bank callbacks are later work.

Audit actions are `DECISION_STARTED`, `DECISION_SCORED`, `DECISION_VERIFIED`,
`DECISION_MANUAL_REVIEW` and `DECISION_DELIVERY_QUEUED`. Metadata contains only
outcomes, scores, stable codes, labels and the queue/transport name.

## Client boundary

`GET /client/session` gains only the generic `verification_outcome` value
`VERIFIED`; `current_step` becomes `completed` for a verified linked session.
`DECISION_IN_PROGRESS` stays behind `verification_in_progress`. The client never
receives component scores, the overall score, reason codes, risk indicators,
weights, floors, thresholds, a breakdown, gate statuses or provider details.
The disclosure guard extends the Step 9 forbidden-term list with the Step 10
scoring vocabulary and checks every automated client payload, not just one
field.

## Development smoke controls

`scripts/smoke_flow.py` accepts `--expect verified|pending_manual_review|rejected`
and validates the case status, generic client outcome and expected reason.
Dev-only overrides use the existing tenant-scoped scenario tables:
`--ai-scenario <label>` selects an AI mock scenario and
`--approval-threshold <0..1>` edits only the disposable smoke bank's threshold.
The printed JSON includes an internal `score_evaluation` breakdown for
verification and manual-review runs; this is a test-harness output and is never
part of a client response.
