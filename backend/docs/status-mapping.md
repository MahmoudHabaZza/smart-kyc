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
| "ID Verification Passed" | `CaseStatus.ID_VERIFICATION_PASSED` | `id_verification_passed` | ID stage clean pass |
| "Biometric Verification Passed" | `CaseStatus.BIOMETRIC_VERIFICATION_PASSED` | `biometric_verification_passed` | Selfie stage clean pass |
| — (internal) | `CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS` | `automated_verification_in_progress` | Celery stage 5 running |
| "Pending Manual Review" | `CaseStatus.PENDING_MANUAL_REVIEW` | `pending_manual_review` | Anything not a clean pass (except blacklist/retry-limit rejection) |
| "Verified" | `CaseStatus.VERIFIED` | `verified` | Terminal: signed decision delivered to bank |
| "Rejected" | `CaseStatus.REJECTED` | `rejected` | Terminal: blacklist match or retry limit exceeded |

Step 6 allows `READY_FOR_ID_VERIFICATION`, `ID_VERIFICATION_IN_PROGRESS`,
`RESUBMISSION_REQUIRED`, `ID_VERIFICATION_PASSED` and
`AUTOMATED_VERIFICATION_IN_PROGRESS` to move to `PENDING_MANUAL_REVIEW`. This is
the explicit fail-safe: an AI crash, exhausted infrastructure retry or bad
provider payload never becomes an auto-approval and never deadlocks the case.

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
