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

## Decision outcomes (reference, not case statuses)

| Meaning | Backend enum | DB value |
| --- | --- | --- |
| Clean pass | `DecisionOutcome.VERIFIED` | `verified` |
| Blacklist match / retry limit | `DecisionOutcome.REJECTED` | `rejected` |
| Needs reviewer | `DecisionOutcome.PENDING_MANUAL_REVIEW` | `pending_manual_review` |
| Client retry requested | `DecisionOutcome.RESUBMISSION_REQUIRED` | `resubmission_required` |
