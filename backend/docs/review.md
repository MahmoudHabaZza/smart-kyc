# Manual review

Review is a bank reviewer side flow. AI stage output is immutable; a human
override is recorded as a separate `manually_passed` stage result with the
reviewer id. Client responses continue to use generic progress and required
actions. Internal gate details and justifications never go to the client or
the bank.

## Queue and case inspection

Reviewer accounts use the bank id stored on the user row. Every queue, case,
document, notification and history query runs inside that tenant. A guessed id
from another bank is reported as `404`.

`GET /review/cases` supports `status`, `reason_code`, `origin`,
`created_from`, `created_to`, `search`, `sort`, `offset` and `limit`. Search
matches a case UUID, exact client reference, or exact 14 digit national ID via
the keyed blind index. Queue responses include a masked national ID only.

`GET /review/cases/{id}` returns submitted and OCR fields for reviewers, stage
telemetry, scoring, internal gate state, risks, documents and allowed actions.
Document metadata never includes storage keys. Document bytes are available
only for ID front, extracted ID portrait and selfie images, with no-store and
nosniff headers; every read is audited.

## Origins and approval

Origin comes from the latest persisted stage result when the state machine
enters `PENDING_MANUAL_REVIEW`:

| Last pipeline area | Review origin | Approval continues at |
| --- | --- | --- |
| ID image, OCR, comparison, forgery, portrait, ID result | `id` | ID passed; client starts biometric verification |
| Selfie quality, liveness, face match, biometric result | `biometric` | Biometric passed; automated verification is queued after commit |
| Completeness, blacklist or government checks | `automated` | Reviewer sourced final decision |
| Scoring/decision engine | `decision` | Reviewer sourced final decision |
| Decision signing failure | `signing` | Existing terminal decision is signed again |

`government_not_found` is an external screening result, so its last persisted
pipeline stage is `government_check` and the intended review origin is
`automated`. This origin describes the pipeline area that requested review; it
does not imply the government record was found or disclose that reason to the
client. The derivation is covered by `test_review_origin_is_derived_from_latest_stage`.

Approval always re-runs blacklist screening for the submitted name and national
ID using the external provider's minimal context. An exact ID hit always
rejects. A name-only hit rejects when the bank is configured to reject it;
otherwise the result must still be clear before approval can continue. A
provider error returns retryable `REVIEW_APPROVAL_RESCREEN_FAILED` and leaves
the task open. Every approved path persists `blacklist_status=CLEAR`.

`POST /review/cases/{id}/approve`, `/reject`, and
`/request-resubmission` require a 10–1000 character justification. It is
encrypted at rest, visible only to the same reviewer in their own history, and
never included in signed decisions, notifications or logs. Repeated identical
actions return the existing result. A different action on a resolved task
returns `REVIEW_TASK_ALREADY_RESOLVED`; a stale open task returns
`REVIEW_CASE_NOT_ACTIONABLE`.

Rejection signs `MANUAL_REJECTION` with `decision_source: manual`. Manual
approval also signs with `decision_source: manual`; automated payloads use
`decision_source: automated`. The field is optional in payload version 1 so
older signed version 1 payloads remain valid. Reviewer identity and justification
are excluded from the payload.

Reviewer resubmission supports `group=id` or `group=biometric`, extends the
session by `REVIEW_SESSION_EXTENSION_SECONDS`, and does not consume retry
counters. The client receives only `UPLOAD_NEW_ID_IMAGE` or
`CAPTURE_NEW_SELFIE`.

## Notifications and history

Notifications contain only case id, task id, origin and stable reason codes.
Read state is stored in a separate `(notification, reviewer)` receipt table so
one reviewer cannot mark another reviewer's item read. Poll
`GET /review/notifications?unread_only=true` every 15–30 seconds; use
`since` and `limit` to bound subsequent polls. Mark one item with
`POST /review/notifications/{id}/read` or all items with
`POST /review/notifications/read-all`.

`GET /review/my-decisions` returns only actions by the authenticated reviewer,
including that reviewer's decrypted justification.

## Operator commands and error codes

- `REVIEWER_PASSWORD=... python -m app.modules.auth.cli create-reviewer --bank-id <id> --email <email>`; without the environment variable, the CLI prompts twice.
- `python -m app.modules.review.cli backfill` idempotently creates missing tasks for existing pending cases.
- `python -m app.modules.delivery.cli requeue --decision-id <id>` resets a permanent failure or expired outbox delivery and attempts it immediately.

Stable action errors include `REVIEW_JUSTIFICATION_REQUIRED`,
`REVIEW_TASK_ALREADY_RESOLVED`, `REVIEW_CASE_NOT_ACTIONABLE`,
`REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR`, and
`REVIEW_APPROVAL_RESCREEN_FAILED`. The final error is retryable (HTTP 503).


## Retention and preserved decisions

After `PII_RETENTION_DAYS` and terminal-case checks, reviewer justifications and
case PII/OCR/correction values are replaced with tombstones. Reviewer action
ids, action outcomes, stable reason codes, stage scores and signed decisions
remain available. Retention never modifies `audit_logs` or a signed decision.
