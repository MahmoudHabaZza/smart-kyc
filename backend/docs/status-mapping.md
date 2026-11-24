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
| "Cancelled - Consent Declined" | `SessionStatus.CANCELLED_CONSENT_DECLINED` | `cancelled_consent_declined` | Terminal: client declined consent |
| "Rejected" | `SessionStatus.REJECTED` | `rejected` | Terminal: pre-case rejection (e.g. national-ID attempt limit, unsigned `Decision` with `case_id = NULL`) or post-case retry-limit rejection (unsigned `Decision` with `case_id` set); reachable from `linked_to_case` |
| — (internal) | `SessionStatus.EXPIRED` | `expired` | Terminal: time limit reached |

`GET /client/session` also exposes a `current_step` derived from the session
status, with a case-status override for ID verification in progress. The exact
status → frontend step mapping is in `docs/flow-mapping.md`.

## Case statuses

| Diagram name | Backend enum | DB value | Notes |
| --- | --- | --- | --- |
| — (internal) | `CaseStatus.CREATED` | `created` | Case row created with encrypted PII |
| "Ready for ID Verification" | `CaseStatus.READY_FOR_ID_VERIFICATION` | `ready_for_id_verification` | ID upload is possible |
| "ID Verification In Progress" | `CaseStatus.ID_VERIFICATION_IN_PROGRESS` | `id_verification_in_progress` | Set atomically after a valid upload by the Step 6 hook; no further upload until a resubmission is requested |
| "Resubmission Required" | `CaseStatus.RESUBMISSION_REQUIRED` | `resubmission_required` | Recoverable failure; retry allowed unless exhausted |
| "ID Verification Passed" | `CaseStatus.ID_VERIFICATION_PASSED` | `id_verification_passed` | ID stage clean pass; biometric capture may start |
| "Biometric Awaiting Selfie" | `CaseStatus.BIOMETRIC_AWAITING_SELFIE` | `biometric_awaiting_selfie` | Entered by `POST /client/biometric/start`; waiting for one selfie |
| "Biometric Verification In Progress" | `CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS` | `biometric_verification_in_progress` | Set atomically by a valid selfie upload; watchdog can redispatch it |
| "Biometric Verification Passed" | `CaseStatus.BIOMETRIC_VERIFICATION_PASSED` | `biometric_verification_passed` | Selfie stage clean pass; the automated handoff hook only logs, no later step runs here |
| — (internal) | `CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS` | `automated_verification_in_progress` | Celery stage 5 running |
| "Pending Manual Review" | `CaseStatus.PENDING_MANUAL_REVIEW` | `pending_manual_review` | Anything not a clean pass (except blacklist/retry-limit rejection) |
| "Verified" | `CaseStatus.VERIFIED` | `verified` | Terminal: signed decision delivered to bank |
| "Rejected" | `CaseStatus.REJECTED` | `rejected` | Terminal: blacklist match or retry limit exceeded |

Step 6 allows `READY_FOR_ID_VERIFICATION`, `ID_VERIFICATION_IN_PROGRESS`,
`RESUBMISSION_REQUIRED`, `ID_VERIFICATION_PASSED` and
`AUTOMATED_VERIFICATION_IN_PROGRESS` to move to `PENDING_MANUAL_REVIEW`. This is
the explicit fail-safe: an AI crash, exhausted infrastructure retry or bad
provider payload never becomes an auto-approval and never deadlocks the case.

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
