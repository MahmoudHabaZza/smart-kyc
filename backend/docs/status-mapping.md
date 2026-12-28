# Status mapping

Diagram names, backend enums and persisted DB values are deliberately kept
separate. This file must be updated in the **same commit** as any status change.

There are two independent status concepts:

- **SessionStatus** — lifecycle of a short-lived, single-use bank-initiated session.
- **CaseStatus** — lifecycle of a verification case, implemented as an explicit
  state machine (`app/modules/cases/state_machine.py`) that rejects illegal
  transitions with `InvalidStateTransitionError`.

Enums are `StrEnum`; SQLAlchemy persists their `.value` via
`Enum(values_callable=enum_db_values)`. API payloads use the same values.

## Session statuses

| Diagram name | Backend enum | DB value | Notes |
| --- | --- | --- | --- |
| — (internal) | `SessionStatus.INITIATED` | `initiated` | Session created, token not yet redeemed |
| — (internal) | `SessionStatus.CONSUMED` | `consumed` | Single-use token redeemed (`used_at` set) |
| — (internal) | `SessionStatus.CONSENT_PENDING` | `consent_pending` | Client on consent screen |
| — (internal) | `SessionStatus.CONSENTED` | `consented` | Consent recorded |
| — (internal) | `SessionStatus.PERSONAL_INFO_SUBMITTED` | `personal_info_submitted` | Personal info captured |
| — (internal) | `SessionStatus.LINKED_TO_CASE` | `linked_to_case` | Verification case created |
| — (internal) | `SessionStatus.COMPLETED` | `completed` | Terminal: flow finished |
| "Cancelled - Consent Declined" | `SessionStatus.CANCELLED_CONSENT_DECLINED` | `cancelled_consent_declined` | Terminal: client declined consent; signed pre-case `cancelled` decision with `CONSENT_DECLINED` |
| "Rejected" | `SessionStatus.REJECTED` | `rejected` | Terminal: pre-case rejection (e.g. national-ID attempt limit, signed `Decision` with `case_id = NULL`) or post-case retry-limit rejection (signed `Decision` with `case_id` set); reachable from `linked_to_case` |
| — (internal) | `SessionStatus.EXPIRED` | `expired` | Terminal: time limit reached |

`GET /client/session` also exposes a `current_step` derived from the session
status, with a case-status override for ID verification in progress. For
automated verification and Step 10, the same response exposes only
`automated_current_stage` and a generic `verification_outcome` (`NONE`,
`VERIFIED`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`). A decision in progress
stays behind `verification_in_progress`; scores, reasons, indicators and
thresholds are never returned. The exact status → frontend step mapping is in
`docs/flow-mapping.md`.

## Case statuses

| Diagram name | Backend enum | DB value | Notes |
| --- | --- | --- | --- |
| — (internal) | `CaseStatus.CREATED` | `created` | Case row created with encrypted PII |
| "Ready for ID Verification" | `CaseStatus.READY_FOR_ID_VERIFICATION` | `ready_for_id_verification` | ID upload is possible |
| "ID Verification In Progress" | `CaseStatus.ID_VERIFICATION_IN_PROGRESS` | `id_verification_in_progress` | Set atomically after a valid upload by the Step 6 hook; no further upload until a resubmission is requested |
| "Resubmission Required" | `CaseStatus.RESUBMISSION_REQUIRED` | `resubmission_required` | Recoverable failure; retry allowed unless exhausted |
| "ID Verification Passed" | `CaseStatus.ID_VERIFICATION_PASSED` | `id_verification_passed` | ID stage clean pass; client session reports `current_step=biometric_start`, `required_action=START_BIOMETRIC` and must call `POST /client/biometric/start` |
| "Biometric Awaiting Selfie" | `CaseStatus.BIOMETRIC_AWAITING_SELFIE` | `biometric_awaiting_selfie` | Entered by `POST /client/biometric/start`; waiting for one selfie |
| "Biometric Verification In Progress" | `CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS` | `biometric_verification_in_progress` | Set atomically by a valid selfie upload; watchdog can redispatch it |
| "Biometric Verification Passed" | `CaseStatus.BIOMETRIC_VERIFICATION_PASSED` | `biometric_verification_passed` | Selfie stage clean pass; Step 9 handoff moves on in the same transaction and dispatches after commit |
| — (internal) | `CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS` | `automated_verification_in_progress` | Step 9 checks running on the `default` queue; covered by the lost-dispatch watchdog |
| "Automated Checks Passed" | `CaseStatus.AUTOMATED_CHECKS_PASSED` | `automated_checks_passed` | All four Step 9 stages passed; Step 10 decision dispatch follows |
| — (internal) | `CaseStatus.DECISION_IN_PROGRESS` | `decision_in_progress` | Step 10 decision running on the `default` queue; covered by the watchdog |
| "Pending Manual Review" | `CaseStatus.PENDING_MANUAL_REVIEW` | `pending_manual_review` | Anything not a clean pass (except blacklist/retry-limit rejection) |
| "Verified" | `CaseStatus.VERIFIED` | `verified` | Terminal: signed automated `Decision` persisted and callback queued |
| "Rejected" | `CaseStatus.REJECTED` | `rejected` | Terminal: blacklist match or retry limit exceeded |

Step 6 allows `READY_FOR_ID_VERIFICATION`, `ID_VERIFICATION_IN_PROGRESS`,
`RESUBMISSION_REQUIRED`, `ID_VERIFICATION_PASSED` and
`AUTOMATED_VERIFICATION_IN_PROGRESS` to move to `PENDING_MANUAL_REVIEW`. This is
the explicit fail-safe: an AI crash, exhausted infrastructure retry or bad
provider payload never becomes an auto-approval and never deadlocks the case.

Step 9 adds `AUTOMATED_VERIFICATION_IN_PROGRESS -> AUTOMATED_CHECKS_PASSED`,
`PENDING_MANUAL_REVIEW` and `REJECTED`. Step 10 adds
`AUTOMATED_CHECKS_PASSED -> DECISION_IN_PROGRESS -> VERIFIED` or
`PENDING_MANUAL_REVIEW`; `REJECTED` remains a Step 9 hard-rejection outcome and
the scoring engine never rejects on a score. `enqueue_decision` now publishes
`run_decision` to the `default` queue with only an opaque `case_id`; final
statuses are idempotent no-ops and `DECISION_IN_PROGRESS` is covered by the
watchdog. The decision engine itself emits only `VERIFIED` (signed by Step
11A) or `PENDING_MANUAL_REVIEW` (unsigned). Step 9 hard rejects and retry-limit
rejections also produce signed terminal decisions. Bank pull, callback delivery,
the untrusted client redirect and independent mock-bank verification are
implemented. Manual-review APIs were added in Step 12: reviewer queue, case
detail, document access, approve/reject/resubmission, notifications, and
reviewer history are described in `docs/review.md` and covered by
`tests/test_review.py` and `tests/test_admin_13a.py`.

### Biometric stages and retry counters (Step 8)

`StageType` adds `selfie_upload`, `selfie_quality`, `liveness`, `face_match`
and `biometric_result`. `BIOMETRIC_VERIFICATION_STAGES` runs the last four in
that order and stops at the first non-`PASSED` outcome; `selfie_upload` is
written by the upload endpoint as telemetry and is not an AI gate. Every new
selfie restarts the pipeline from `selfie_quality`.

| RetryStage value | Max attempts | Consumed by |
| --- | --- | --- |
| `selfie_upload` | 3 | Invalid selfie file uploads only |
| `selfie_quality` | 3 | Definite selfie-quality failures |
| `liveness_face_match` | 3 | Definite liveness and face-match failures (shared by product decision) |

`CaseStatus.RESUBMISSION_REQUIRED` now carries a `resubmission_group` of `id`
or `biometric`; biometric failures use `biometric`, so
`GET /client/session` maps it to `required_action = CAPTURE_NEW_SELFIE` instead
of an ID upload/correction action. `WAIT` covers in-progress/passed/manual/
automated states, `NONE` covers exhausted upload limits and terminal states.
A reviewer-only hook permits
`PENDING_MANUAL_REVIEW → BIOMETRIC_VERIFICATION_IN_PROGRESS` without consuming
any retry counter; normal client requests cannot use that edge. Exhausted
retry stages move directly to `REJECTED` with an unsigned `Decision`;
borderline/ambiguous/ERROR/timeout outcomes move to `PENDING_MANUAL_REVIEW`
with `AI_PROCESSING_FAILURE` for provider errors.

### Automated stages (Step 9)

`StageType` adds `completeness_check`, `blacklist_screening`,
`government_check` and `automated_checks_result`.
`AUTOMATED_VERIFICATION_STAGES` runs them in exactly that order and stops at the
first non-`PASSED` outcome. Blacklist screening deliberately precedes the
government lookup so a known bad actor is rejected without querying the fake
registry. These are stage names, not client outcomes; older labels including
`data_match`, `forgery`, `ocr_extraction`, `data_comparison`,
`forgery_detection`, `portrait_extraction`, `id_result`, `government` and
`blacklist` remain for historical rows and must not be renamed.

The client receives only the current `StageType` value in
`automated_current_stage` plus generic `verification_outcome` values. Internal
`BlacklistStatus` (`not_run`, `clear`, `match`, `unavailable`),
`GovernmentStatus` (`not_run`, `match`, `mismatch`, `not_found`, `unavailable`,
`failed`), reason codes and field values are never returned to the client.

### Step 9 decision reason codes (reference only)

These are `ErrorCode` values stored in unsigned `Decisions`, stage results and
audit metadata; they are not case statuses and never become client messages.

| Code | Internal meaning |
| --- | --- |
| `INCOMPLETE_VERIFICATION` | Missing evidence or prior passed stage; routes to manual review, not resubmission |
| `BLACKLIST_MATCH` | Exact ID hit, or default action for a name-only hit; rejects |
| `BLACKLIST_NAME_ONLY_REVIEW` | Name-only hit under a bank `manual_review` override |
| `BLACKLIST_UNAVAILABLE` | Blacklist error/timeout; routes to manual review |
| `GOV_IDENTITY_MISMATCH` | Name/DOB/gender comparison failed |
| `GOV_RECORD_NOT_FOUND` | Fake registry returned `not_found` |
| `GOV_UNAVAILABLE` | Temporary registry error/timeout |
| `GOV_VERIFICATION_FAILED` | Permanent registry error or invalid payload |
| `EXTERNAL_THRESHOLDS_INVALID` | Missing/unknown/invalid bank thresholds; fails before stage writes |
| `EXTERNAL_ERROR` | Wrapper-level service error |
| `EXTERNAL_TIMEOUT` | Wrapper-level timeout |
| `EXTERNAL_INVALID_RESPONSE` | Strict result-model validation failure; non-retryable |
| `EXTERNAL_SCENARIO_INVALID` | Unknown dev CLI scenario/service label |

### Step 10 scoring reason codes (reference only)

These are `ErrorCode` values stored in `score_evaluations`, audit metadata and
unsigned decisions. They are internal codes, never client messages. See
`docs/scoring.md` for the fixed rule order.

| Code | Internal meaning |
| --- | --- |
| `GATE_NOT_CLEAR` | Blacklist is not `clear` or government status is not `match`; gates are re-checked in the engine |
| `SCORING_CONFIG_INVALID` | Missing/extra/out-of-range weights, threshold or floor values |
| `SCORING_EVIDENCE_INCOMPLETE` | At least one component has no passing stage evidence |
| `SCORING_COMPONENT_FLOOR_FAILED` | A component score is below its bank floor |
| `SCORING_RISK_INDICATOR_DETECTED` | A fixed residual-risk label was detected |
| `LOW_OVERALL_SCORE` | Weighted score is below the bank approval threshold |
| `AI_PROCESSING_FAILURE` | Reused when an unexpected decision-engine error occurs; fails safe to manual review |

## AI provider statuses (stage telemetry, not case statuses)

| Backend enum | DB value | Meaning |
| --- | --- | --- |
| `AIStatus.PASS` | `pass` | Clean provider result; the runner may advance the case |
| `AIStatus.REVIEW` | `review` | Ambiguous result; the stage requests manual review |
| `AIStatus.FAIL` | `fail` | Definite negative indicator or exhausted retries |
| `AIStatus.ERROR` | `error` | Timeout, exception or invalid payload; requires `error_code` |

`AIStatus.ERROR` was added by migration `6a1c4d8e2b7f`; PostgreSQL enum values
are only added, never removed, on downgrade. Stage rows also store
`provider_name`, `provider_version`, `duration_ms` and `error_code`; indicators
are bounded `[0, 1]` and contain no PII. Stable wrapper codes are `AI_TIMEOUT`,
`AI_EXCEPTION`, `AI_INVALID_RESULT`, `AI_INVALID_IMAGE_INPUT`; pipeline
fail-safe codes are `STAGE_CRASH` and `AI_PROCESSING_FAILURE`.

## Decision outcomes (reference, not case statuses)

| Meaning | Backend enum | DB value |
| --- | --- | --- |
| Clean pass | `DecisionOutcome.VERIFIED` | `verified` |
| Blacklist match / retry limit | `DecisionOutcome.REJECTED` | `rejected` |
| Needs reviewer | `DecisionOutcome.PENDING_MANUAL_REVIEW` | `pending_manual_review` |
| Client retry requested | `DecisionOutcome.RESUBMISSION_REQUIRED` | `resubmission_required` |
| Consent declined before a case | `DecisionOutcome.CANCELLED` | `cancelled` |

Step 10 emits only `VERIFIED` and `PENDING_MANUAL_REVIEW`. Step 9 hard rejects
remain `REJECTED`; the engine never emits `REJECTED`, `CANCELLED` or
`RESUBMISSION_REQUIRED`. Step 11A signs `VERIFIED`, `REJECTED` and `CANCELLED`
rows with a version-1 canonical Ed25519 payload and queues one delivery row;
`PENDING_MANUAL_REVIEW` and `RESUBMISSION_REQUIRED` stay unsigned. The new
`cancelled` label is persisted only for a signed pre-case consent decline with
`case_id = NULL`.

Delivery rows use `pending|processing|sent|failed|permanent_failure|expired`;
only `sent` means the receiver accepted the signed webhook. The bank pull has
three states: `PENDING` and `PENDING_REVIEW` expose only `state`/`session_id`,
while `FINAL` alone adds `payload`, `signature`, `kid`, `algorithm`,
`decision_id` and `status`. Client redirects use lowercase `verified`,
`rejected`, `pending_review` and `cancelled` and are never a decision channel.
The mock bank stores accepted decisions with `signature_verified = true` and a
per-delivery `delivery_attempts` count; rejected webhooks are not stored.

Manual review routes to a tenant task. Its origin is centralized at the case
transition into `PENDING_MANUAL_REVIEW`: ID stages map to `id`; selfie quality,
liveness, face match and biometric result map to `biometric`; completeness,
blacklist and government stages map to `automated`; a scoring decision maps to
`decision`; a signed-decision failure maps to `signing`. The latest result's
stable reason codes are persisted on both the case and review task. Existing
pending cases can be repaired with `python -m app.modules.review.cli backfill`.

Reviewer approval re-screens the submitted identity before any resume. ID
origin continues at biometric start; biometric origin queues automated checks;
automated and decision origins produce a reviewer-sourced terminal decision;
signing origin retries the existing terminal signature. Review resubmission
returns to `RESUBMISSION_REQUIRED` without incrementing a retry counter.


## Retention behavior

Retention changes no case status. Only `verified` and `rejected` are terminal for
privacy processing. Expired encrypted document files are deleted and document
rows become `deleted`; older terminal cases keep their status, scores, stage
names and decisions while encrypted PII, OCR, correction values and reviewer
justifications become fixed tombstones. Non-terminal cases are never changed.
