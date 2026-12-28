# Flow mapping (Step 11B: bank app → client → ID upload → biometric selfie → automated checks → signed decision → bank/client/mock-bank hand-off)

This document is the contract between the frontend, the bank's own app and the
backend. Status names and DB values are also listed in `docs/status-mapping.md`.
Step 9 adds backend-triggered completeness, mock blacklist and mock government
checks; Step 10 adds deterministic scoring; Step 11A signs terminal decisions,
delivers them through an authenticated outbox and exposes bank pull plus an
untrusted client redirect; Step 11B adds an independent dev-only mock bank
receiver that verifies the exported raw-byte contract. Manual-review and admin
APIs are still not implemented.

## Actors and credentials

| Actor | Credential | Accepted on | Tenant source |
| --- | --- | --- | --- |
| Platform staff | `Authorization: Bearer <JWT>` (`typ=platform`, `aud=ekyc-platform`) | `/auth/*`, `/audit/*` | Persisted user row |
| Bank app | `X-API-Key: <key>` | `/bank/*` | Persisted `bank_api_keys` row (never request input) |
| Applicant (client) | `Authorization: Bearer <JWT>` (`typ=client`, `aud=ekyc-client`) | `/client/*` | Persisted `verification_sessions` row loaded from the token's `sub` |

Token types are deliberately disjoint: a client JWT is rejected by platform
endpoints and a platform JWT is rejected by client endpoints. API keys are
stored only as SHA-256 hashes; the raw key is printed once by the CLI.

## Endpoints

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/bank/sessions` | Bank API key | Create a session, or reissue a launch token for an open `client_reference` |
| `GET` | `/.well-known/ekyc-keys` | None | Published Ed25519 public JWKS for signature verification |
| `GET` | `/bank/sessions/{session_id}/decision` | Bank API key | Pull one unexpired signed decision with canonical payload and signature |
| `GET` | `/client/session/redirect` | Client JWT | `303` to the registered `return_url` with only `session_id` and lowercase `outcome` (untrusted) |
| `POST` | `/client/session/redeem` | None (public, IP-limited) | Atomically consume a single-use launch token and issue a client JWT |
| `GET` | `/client/session` | Client JWT | Poll session/case status, current step, retry counters, ID/biometric progress, `automated_current_stage`, generic `verification_outcome`, upload totals, `required_action` and stable error codes |
| `GET` | `/client/consent-notice?lang=ar` (or `en`) | None | Return the current versioned notice and its content hash |
| `POST` | `/client/consent` | Client JWT | Record `accepted`/`declined` against a notice version |
| `POST` | `/client/personal-info` | Client JWT | Validate, encrypt and persist PII; create the case in one transaction |
| `POST` | `/client/id-document` | Client JWT | Upload one ID-front image as multipart field `file` |
| `POST` | `/client/biometric/start` | Client JWT | Idempotently enter biometric capture after a passed ID check |
| `POST` | `/client/selfie` | Client JWT | Upload one encrypted selfie as multipart field `file` |

All errors use `{"error": {"code", "message", "details"}}`. Personal-information
validation details contain `{"errors": [{"field": ..., "code": ...}]}` with the
field codes from `FieldErrorCode` in `app/core/errors.py`; `INVALID_FILE`
details contain `reason_code` and `attempts_remaining`.

The separate dev-only `mock_bank` service (Compose port `9000`) exposes
`GET /health`, `POST /applications`, `POST /webhook`, `GET /decisions` and
`GET /decisions/{session_id}`. It is an independent verifier, not a platform
client endpoint: it has no API keys, no platform secrets and no access to the
platform database. Its webhook contract and error codes are authoritative in
`docs/bank-integration.md`.

## Frontend step mapping

`GET /client/session` returns `current_step` computed from `SessionStatus`,
with one case-status override after an upload:

| Session status | Case status | `current_step` |
| --- | --- | --- |
| `initiated`, `consumed`, `consent_pending` | — | `consent` |
| `consented` | — | `personal_info` |
| `personal_info_submitted` | — | `id_verification` |
| `linked_to_case` | `id_verification_in_progress` | `id_verification_in_progress` |
| `linked_to_case` | `id_verification_passed` | `biometric_start` |
| `linked_to_case` | `biometric_awaiting_selfie` | `selfie_capture` |
| `linked_to_case` | `biometric_verification_in_progress`, `biometric_verification_passed` | `biometric_verification_in_progress` |
| `linked_to_case` | `automated_verification_in_progress`, `automated_checks_passed`, `decision_in_progress`, `pending_manual_review`, `rejected` | `verification_in_progress` |
| `linked_to_case` | `verified` | `completed` |
| `linked_to_case` | any other case status | `id_verification` |
| `completed` | — | `completed` |
| `cancelled_consent_declined` | — | `cancelled` |
| `rejected` | — | `rejected` |
| `expired` | — | `expired` |

`case_status` is `null` until the personal information is accepted; afterwards
the case starts at `ready_for_id_verification`. A valid upload moves it to
`id_verification_in_progress`; an invalid upload from that state is not possible
because uploads are only accepted in `ready_for_id_verification` or
`resubmission_required`.

## Bank session rules

- `client_reference` is bank-scoped and idempotent. Reusing an open reference
  returns the same `session_id` with a **new** launch token; the old token is
  invalidated. Closed/expired references return `SESSION_INVALID`.
- `return_url` must exactly match an entry in the bank's
  `allowed_redirect_urls` allow-list; otherwise `REDIRECT_URL_NOT_ALLOWED`.
  Provisioning rejects non-http(s) URLs.
- `language` must be `ar` or `en`; the bank's `default_language` is used when
  omitted. Invalid values return `INVALID_LANGUAGE`.
- Launch tokens are single-use and expire at `expires_at`. Concurrent
  redemption is settled by one conditional `UPDATE`, so only one caller wins.
  Replays return `SESSION_CONSUMED`; expired tokens return `SESSION_EXPIRED`;
  unknown tokens return `SESSION_INVALID`.
- Sessions expire lazily on the next client request (`SESSION_EXPIRED`) and
  proactively via the Celery beat task `expire_stale_sessions`
  (`SESSION_EXPIRY_SCAN_SECONDS`).

## Consent

- The notice is versioned in `app/modules/consent/notices.py`; its hash is
  stored on the consent row and in the audit event.
- A decision is final: repeating the same decision is idempotent, flipping it
  returns `CONSENT_DECISION_CONFLICT`. Submitting a stale version returns
  `VALIDATION_ERROR` with `VERSION_MISMATCH`.
- `declined` cancels the session (`cancelled_consent_declined`) and returns the
  bank's `return_url`. `accepted` moves the session to `consented`.

## Personal information and national ID

Required fields: `full_name`, `date_of_birth` (ISO date), `address`,
`national_id`, `gender` (`male`/`female`). Arabic-Indic digits are normalised
before validation. Validation reports all failing fields at once; a validation
failure consumes no retry counter and leaves the session at `consented` so the
client can correct and resubmit.

The Egyptian national ID uses **only published structural rules — no check
digit**: 14 digits after normalisation, century marker `2`/`3`, a real
non-future date, governorate `01`–`25` or `88` (born abroad), and gender parity
of digit 13. The parsed date/gender must match the submitted values.

The personal-information submission is one transaction: PII is encrypted at
rest, the blind index is keyed separately, the case is created at
`ready_for_id_verification`, the session moves to `linked_to_case`, and the
audit events are appended. A second submission returns `PERSONAL_INFO_CONFLICT`.
Responses contain only a masked national ID and never full PII.

Abuse limit: at most `NATIONAL_ID_MAX_CASES` cases per national ID **per bank**
within `NATIONAL_ID_WINDOW_SECONDS`. The count matches the keyed blind index in
the active tenant scope; attempts made by other banks never contribute and no
cross-bank counter exists. When exceeded, no case is created; instead the
session becomes `rejected` and a **signed** `Decision` is stored with
`session_id` and `case_id = NULL`; the bank callback is queued in the same
transaction.

## ID document upload (Step 5)

`POST /client/id-document` accepts exactly one multipart field named `file` and
only when the case is `ready_for_id_verification` or `resubmission_required`.
Any other `case_status` returns `SESSION_NOT_READY` with
`details.case_status`. Missing files return `FILE_REQUIRED`; the client
filename and `Content-Type` are ignored. Validation uses magic bytes, a
streaming hard cap (`DOCUMENT_MAX_UPLOAD_BYTES`, default 8 MB), Pillow decode
with `DOCUMENT_MAX_PIXELS`, dimension and aspect-ratio bounds, and rejects
corrupt/truncated and animated images. EXIF orientation is applied before the
image is re-encoded as a metadata-free JPEG; GPS/EXIF bytes are discarded.

Invalid uploads return `INVALID_FILE` with a stable `details.reason_code` from
`FileErrorCode` and `details.attempts_remaining`. Only `file_upload` is
decremented; other stage counters are untouched. The first invalid upload from
`ready_for_id_verification` moves the case to `resubmission_required`; a later
invalid upload stays there. The third failure rejects the case and session,
stores a signed `Decision` with reason `RETRY_LIMIT_EXCEEDED`, and audits
both the invalid upload and the rejection. The client JWT is rejected on later
client requests because the session is terminal.

A successful upload returns `document_id`, `case_id`, `case_status`,
`version`, `checksum_sha256`, `duplicate_document_hash` and `next_step`; it
never returns a storage path, filename or PII. `duplicate_document_hash` is
true only when another **non-deleted case of the same bank** shares the
normalised SHA-256; other banks' cases are deliberately excluded. A new upload
for a resubmission supersedes the previous Active document (status
`superseded`), and later stages must select the latest Active `ID_FRONT` row.

Encrypted bytes are written first under an opaque
`{bank_id}/{case_id}/{uuid}` key using an AES-256-GCM data key wrapped by the
versioned `STORAGE_MASTER_KEYS` ring. The `documents` row is created afterwards;
any later DB/status failure deletes the file, and a periodic
`cleanup_orphan_documents` task removes stale files that never got a row.
`GET /client/session` adds `id_document_uploaded`, `id_document_version` and
`last_error_codes` (stable reason codes only). The
`enqueue_id_verification(case_id)` hook still sets
`id_verification_in_progress` in the upload transaction, but Step 6 registers an
after-commit callback that dispatches `run_id_verification` to the dedicated
`ai` queue with only `bank_id` and `case_id` as string arguments. The callback
is discarded on rollback; broker failures are logged and do not fail the
committed upload. Internal `DocumentService.read_content` allows only
same-bank reviewers and audits `document_accessed`; no reviewer HTTP endpoint
exists yet.

## Biometric verification (Step 8)

One encrypted selfie is used for both liveness and ID-portrait face matching.
The Step 8 gates are unchanged; Step 9 now performs the government and blacklist
checks, and Step 10 scores the clean result. The scoring engine does not change
any Step 8 gate.

### Eligibility and `POST /client/biometric/start`

| Condition | Result |
| --- | --- |
| Session is not `linked_to_case`, or no case row exists | `409 BIOMETRIC_NOT_ALLOWED` |
| Case is `rejected`, `pending_manual_review`, `verified`, `automated_verification_in_progress` or `biometric_verification_passed` | `409 BIOMETRIC_NOT_ALLOWED` |
| Case is `created`, `ready_for_id_verification` or `id_verification_in_progress` | `409 ID_VERIFICATION_REQUIRED` |
| Case is `resubmission_required` with resubmission group `id` | `409 ID_VERIFICATION_REQUIRED` |
| Case has no active encrypted `ID_PORTRAIT` | `409 ID_VERIFICATION_REQUIRED` |
| `id_verification_passed` | Move to `biometric_awaiting_selfie`, audit `biometric_started`, return `idempotent: false` |
| `biometric_awaiting_selfie`, `biometric_verification_in_progress`, or biometric `resubmission_required` | Idempotent success, return `idempotent: true`, no new audit |

The response contains only `case_id`, `case_status`, `capture_instructions`,
`attempts_remaining` and `idempotent`. Capture codes are stable:
`CAPTURE_ONE_CLEAR_FACE_SELFIE`, `LOOK_STRAIGHT_AT_CAMERA`,
`ENSURE_EVEN_LIGHTING`, `REMOVE_FACE_COVERINGS`.

### `POST /client/selfie`

The single multipart field is `file`. Validation mirrors Step 5 but uses
independent settings: `SELFIE_MAX_UPLOAD_BYTES` (8 MB), `SELFIE_MIN_WIDTH`/
`SELFIE_MIN_HEIGHT` (300), `SELFIE_MAX_WIDTH`/`SELFIE_MAX_HEIGHT` (8000),
`SELFIE_MAX_PIXELS` (40,000,000), `SELFIE_MAX_ASPECT_RATIO` (4.0),
`SELFIE_ALLOWED_FORMATS` (JPEG/PNG/WEBP) and `SELFIE_RETENTION_DAYS` (90).
Magic bytes decide the real format; EXIF/GPS data is stripped and a
metadata-free JPEG is stored under an opaque key with envelope encryption.

- Invalid files return `INVALID_FILE` with `reason_code` from `FileErrorCode`
  and `attempts_remaining`; they consume only `selfie_upload`. Three failures
  reject the case and session, store a signed `Decision` with
  `RETRY_LIMIT_EXCEEDED` and audit it.
- `MAX_TOTAL_SELFIE_UPLOADS=6` counts every attempt reaching the service,
  invalid attempts included. The seventh attempt returns
  `409 TOTAL_UPLOAD_LIMIT_EXCEEDED`, is audited as
  `biometric_total_upload_limit_exceeded`, and is committed before refusal.
  `required_action` becomes `NONE`.
- Rate limits use Redis fixed windows keyed by session **and** client IP
  (`SELFIE_UPLOAD_MAX_REQUESTS=20`, `SELFIE_UPLOAD_WINDOW_SECONDS=300`). A
  rate-limited request returns `429 RATE_LIMITED` before any counter changes.
- Every valid selfie supersedes the previous active `SELFIE` document, clears
  stale `biometric_failure_codes`, and sets
  `biometric_verification_in_progress` with `biometric_current_stage =
  selfie_quality`. `enqueue_biometric_verification` queues
  `run_biometric_verification` to the `ai` queue only after commit, with only
  `bank_id` and `case_id` as string arguments. The partial unique index
  `uq_documents_active_selfie_per_case` and a loop-scoped lock guarantee one
  active selfie and one delivery per case.
- `duplicate_selfie_hash` is flag-only and compares other non-deleted cases of
  the **same bank**. `selfie_equals_id_image` compares the active `ID_FRONT`/
  `ID_PORTRAIT` checksum. Neither flag rejects or auto-passes the case.

### Ordered stages and routing

`BIOMETRIC_VERIFICATION_STAGES` stops at the first non-`PASSED` gate:

| Stage | Retry counter | Definite negative | Borderline/REVIEW |
| --- | --- | --- | --- |
| `selfie_quality` | `selfie_quality` | quality code → resubmit | `SELFIE_QUALITY_INSUFFICIENT` → manual review |
| `liveness` | `liveness_face_match` | `LIVENESS_UNCERTAIN` (borderline) → resubmit | `LIVENESS_SUSPECTED` (score <= suspicious_max) → manual review |
| `face_match` | `liveness_face_match` | `FACE_NOT_DETECTED`/`FACE_MISMATCH` → resubmit | `FACE_MATCH_AMBIGUOUS` → manual review |
| `biometric_result` | none on pass | — | sets `BIOMETRIC_VERIFICATION_PASSED` |

Each counter allows `MAX_STAGE_ATTEMPTS=3`. Liveness and face match deliberately
share `liveness_face_match`; a new selfie restarts all four stages. Exhausted
retries reject directly with a signed `Decision` whose reasons include
`RETRY_LIMIT_EXCEEDED`. Every other non-clean outcome is
`PENDING_MANUAL_REVIEW`, including provider `ERROR`/timeout, which always adds
`AI_PROCESSING_FAILURE`. A reviewer may resume a biometric review through
`reviewer_resubmit_biometrics`; that hook reuses the captured selfie and
consumes no retry counter. On a clean `biometric_result`, the same transaction
moves the case to `AUTOMATED_VERIFICATION_IN_PROGRESS` and registers
`enqueue_automated_verification` after commit; Step 9 then runs on `default`.

### Per-bank thresholds

`biometric_thresholds` is tenant-owned JSON, seeded for existing banks in
migration `e4b7c1a9d3f2` and in `create_bank`. Defaults: quality minima
`face_visibility`, `resolution`, `lighting`, `blur`, `position`, `presence`
and `selfie_quality_min_score` are `0.70`; `liveness_pass_min=0.80`,
`liveness_suspicious_max=0.40`, `face_match_match_min=0.80` and
`face_match_ambiguous_min=0.60`. Validation requires exactly those keys,
numeric values in `[0, 1]`, `suspicious_max < pass_min` and
`ambiguous_min < match_min`. A bad row raises
`500 BIOMETRIC_THRESHOLDS_INVALID`; there is no silent fallback to defaults.
ID thresholds in `scoring_configs.id_thresholds` are untouched.

### Progress payload and error codes

`GET /client/session` adds `biometric_current_stage`,
`biometric_failure_codes`, `biometric_attempts_remaining` with
`selfie_upload`/`selfie_quality`/`liveness_face_match`, `total_selfie_uploads`
and `required_action`. `required_action` is `CAPTURE_NEW_SELFIE` for
`biometric_awaiting_selfie` or biometric `resubmission_required`, `WAIT` for
in-progress/passed/manual/automated states, `NONE` for exhausted upload limits,
and the existing ID actions otherwise. Progress, audit metadata and logs carry
only stable codes, stage names and counts — no PII, storage keys or similarity
scores. Provider telemetry in `stage_results` is the only place scores live.

Step 8 error codes: `BIOMETRIC_NOT_ALLOWED`, `ID_VERIFICATION_REQUIRED`,
`BIOMETRIC_THRESHOLDS_INVALID`, `SELFIE_NO_FACE`, `SELFIE_FACE_NOT_VISIBLE`,
`SELFIE_LOW_RESOLUTION`, `SELFIE_TOO_DARK`, `SELFIE_BLURRY`,
`SELFIE_FACE_OFF_CENTER`, `SELFIE_QUALITY_INSUFFICIENT`, `LIVENESS_SUSPECTED`,
`LIVENESS_UNCERTAIN`, `FACE_NOT_DETECTED`, `FACE_MISMATCH`,
`FACE_MATCH_AMBIGUOUS`, plus reused `INVALID_FILE`,
`RATE_LIMITED`, `RETRY_LIMIT_EXCEEDED`, `TOTAL_UPLOAD_LIMIT_EXCEEDED` and
`AI_PROCESSING_FAILURE`.

Step 8 audit actions: `biometric_started`, `selfie_document_uploaded`, `selfie_document_rejected_invalid`,
`selfie_document_superseded`, `biometric_total_upload_limit_exceeded`,
`biometric_stage_started`, `selfie_quality_passed`, `selfie_quality_failed`,
`liveness_passed`, `liveness_failed`, `face_match_passed`, `face_match_failed`,
`biometric_result_passed`, `biometric_result_failed`,
`biometric_verification_passed`, `biometric_verification_manual_review`,
`biometric_verification_resubmission_required`, `biometric_automated_handoff`,
`reviewer_resubmission_no_retry` and reused `retry_limit_exceeded`.

## Automated verification (Step 9)

No client endpoint starts this stage group. `run_automated_verification` is
published by the Step 8 after-commit hook with only `bank_id` and `case_id` as
strings, routed to the `default` queue (I/O-bound, unlike the `ai` queue).
`AUTOMATED_VERIFICATION_IN_PROGRESS` is also in the watchdog's redispatch set.
A clean run finishes at `AUTOMATED_CHECKS_PASSED` and calls `enqueue_decision`
after commit, which dispatches Step 10 to the `default` queue. Step 11A then
signs and delivers terminal decisions; manual-review APIs remain unimplemented.

`AUTOMATED_VERIFICATION_STAGES` is fixed: `completeness_check` →
`blacklist_screening` → `government_check` → `automated_checks_result`. These
are `StageType` values; blacklist runs before the government lookup so a known
bad actor is rejected without querying the fake registry (a deliberate
deviation from Activity Diagram 4). Historical labels such as `data_match`,
`forgery`, `ocr_extraction`, `data_comparison`, `forgery_detection`,
`portrait_extraction`, `id_result`, `government` and `blacklist` remain for
older stage rows and are never renamed.

### Service wrapper and mock contract

`invoke_external` is the single call path. Provider methods take no arguments:
case fields and the DB session live in a wrapper-only `ContextVar`, and results
must pass strict Pydantic validation (`GovernmentResult`, `BlacklistResult`,
`AutomatedCheckResult`). Timeouts, exceptions and malformed payloads become
typed `ERROR` results. `GOV_PROVIDER` and `BLACKLIST_PROVIDER` accept only
`mock`; unknown values fail startup, and mocks/scenario writes require
development or `ALLOW_MOCK_AI_IN_PROD=true`. Mock clients read only the
platform-owned `mock_gov_records` and `mock_blacklist_entries` tables.

| Setting | Default | Purpose |
| --- | --- | --- |
| `EXTERNAL_CALL_TIMEOUT_SECONDS` | `5.0` | Per-call `asyncio.wait_for` bound |
| `EXTERNAL_SERVICE_MAX_RETRIES` | `2` | Extra in-task attempts after the first call |
| `EXTERNAL_RETRY_BACKOFF_SECONDS` | `1.0` | Base delay; retry `i` sleeps `1.0 * 2**i` seconds |

Only transient service failures and timeouts are retried inside the task; a
malformed payload (`EXTERNAL_INVALID_RESPONSE`) and permanent registry errors
are not. These retries never consume `RetryStage` counters. `ERROR` and timeout
outcomes always request manual review, never auto-approval.

### Per-bank thresholds and routing

`scoring_configs.external_thresholds` is tenant-scoped, seeded by `create_bank`
and migration `f7c2a9d4b6e1`. It has exactly `gov_name_similarity_min=0.80` and
`blacklist_name_only_action=reject` (or `manual_review`). Strict validation
raises `500 EXTERNAL_THRESHOLDS_INVALID` before any stage write; no silent
fallback exists.

| Outcome | Case status / stable code |
| --- | --- |
| Missing personal field, OCR data, active ID portrait or passed ID/biometric stage | `pending_manual_review` / `INCOMPLETE_VERIFICATION`; system-integrity gap, not `resubmission_required` |
| Blacklist `ID_EXACT` | `rejected` / `BLACKLIST_MATCH`; government check is skipped |
| Blacklist `NAME_ONLY` | `rejected` / `BLACKLIST_MATCH` by default; `pending_manual_review` / `BLACKLIST_NAME_ONLY_REVIEW` with bank override |
| Blacklist error/timeout | `pending_manual_review` / `BLACKLIST_UNAVAILABLE` |
| Registry temporary error/timeout | `pending_manual_review` / `GOV_UNAVAILABLE` |
| Registry permanent error or invalid payload | `pending_manual_review` / `GOV_VERIFICATION_FAILED` |
| Registry `not_found` | `pending_manual_review` / `GOV_RECORD_NOT_FOUND` |
| Name/DOB/gender mismatch | `pending_manual_review` / `GOV_IDENTITY_MISMATCH` |
| All stages clean | `automated_checks_passed`; decision hook dispatches Step 10 |

A future reviewer must not approve unless `blacklist_status == clear`; that is a
forward constraint for Step 12, not a current endpoint. Step 10 independently
re-checks both gates before scoring.

### Dev scenarios and client payload

`external_scenario_overrides` is tenant-scoped and stores only IDs and labels.
Government labels: `match`, `mismatch_name`, `mismatch_dob`, `mismatch_gender`,
`not_found`, `temporary_error`, `permanent_error`, `invalid_response`, `timeout`.
Blacklist labels: `clear`, `id_match`, `name_match`, `error`, `invalid_response`,
`timeout`. The `all` service shortcut accepts either label set.

```bash
python -m app.external.cli set-scenario --case-id <uuid> --service government --scenario timeout
python -m app.external.cli set-scenario --case-id <uuid> --service blacklist --scenario name_match
python -m app.external.cli list-scenario --case-id <uuid>
python -m app.external.cli clear-scenario --case-id <uuid> --service blacklist
```

`GET /client/session` adds `automated_current_stage` (a stage name) and
`verification_outcome` (`NONE`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`). It
never exposes `BLACKLIST_*`/`GOV_*` codes or statuses, list/match types,
similarity scores, names, addresses or national IDs. Stage results, audit
metadata, decisions and logs carry only identifiers, stage names, stable codes,
counts, field/list/match-type labels and the non-PII `name_similarity` ratio,
never field values.

Step 9 error codes are `INCOMPLETE_VERIFICATION`, `BLACKLIST_MATCH`,
`BLACKLIST_NAME_ONLY_REVIEW`, `BLACKLIST_UNAVAILABLE`, `GOV_IDENTITY_MISMATCH`,
`GOV_RECORD_NOT_FOUND`, `GOV_UNAVAILABLE`, `GOV_VERIFICATION_FAILED`,
`EXTERNAL_THRESHOLDS_INVALID`, `EXTERNAL_ERROR`, `EXTERNAL_TIMEOUT`,
`EXTERNAL_INVALID_RESPONSE` and `EXTERNAL_SCENARIO_INVALID`.

## Automated decision (Step 10)

No client endpoint starts the decision. The Step 9 result stage queues
`enqueue_decision(case_id)` after commit; it publishes only the opaque case id
to `run_decision` on the `default` queue. The task resolves the tenant from the
locked case row, accepts only `automated_checks_passed` or
`decision_in_progress`, and treats final statuses as idempotent no-ops.
`decision_in_progress` is watchdog-redispatchable via `dispatch_decision`.

The pure engine scores six components (`image_quality`, `ocr_confidence`,
`data_consistency`, `forgery_authenticity`, `liveness`, `face_match`) using
tenant-owned weights, a bank approval threshold (default `0.80`) and component
floors (default `0.70`, except `liveness` and `face_match` at `0.80`). Weights
are normalised to exactly 1.0. Gates are re-checked first; the fixed rule order
is gates → incomplete evidence → floors → fixed risk labels → low overall score
→ verified. A score never rejects: every non-verified path becomes
`pending_manual_review`. Bad configuration is `SCORING_CONFIG_INVALID` and an
unexpected engine error is `AI_PROCESSING_FAILURE`; neither auto-approves.
Full internal rules and persisted evidence are in `docs/scoring.md`.

One PII-free `score_evaluations` row is written once per decided case. The
decision task creates a signed `Decision` for `verified` with
`source=automated`; the linked session becomes `completed`, and the Step 11A
outbox row is queued after commit. Audits use `decision_started`,
`decision_scored`, `decision_verified`, `decision_manual_review` and
`decision_delivery_queued`.

`GET /client/session` gains only `verification_outcome = "VERIFIED"`;
`current_step` becomes `completed`. `decision_in_progress` stays behind
`verification_in_progress`. The response never contains scores, reason codes,
risk labels, weights, thresholds, gate statuses or a breakdown. The dev smoke
script exposes an internal breakdown only in its printed JSON and accepts
`--expect verified|rejected|pending_manual_review|cancelled`,
`--approval-threshold`, `--ai-scenario`, `--via-mock-bank`, `--webhook-down N`
and `--tamper-check` for disposable smoke banks. Every smoke result prints
`outcome`, `kid`, `signature_verified`, `delivery_attempts` and
`client_redirect_url`.

## Signed decisions and bank/client hand-off (Steps 11A/11B)

Terminal outcomes are `verified`, `rejected` and the new pre-case `cancelled`;
`pending_manual_review` and `resubmission_required` remain unsigned. A signed
row is immutable in PostgreSQL and SQLite tests. Its canonical version-1 JSON
is sorted, compact UTF-8 with microsecond UTC timestamps ending in `Z`, and
contains only ids, outcome, timestamps, nonce, kid, three boolean evidence flags
and (for `rejected`/`cancelled`) reason codes. It exposes no score, threshold,
PII or image. `decision_ttl_seconds` (300) bounds replay. Envelope details are
in `README.md`; public keys are at `GET /.well-known/ekyc-keys`.

Signing happens before the transaction commits. A `verified` row whose signing
fails becomes `pending_manual_review` with `SIGNATURE_FAILURE`; `rejected` and
`cancelled` retain their outcome and retry with bounded backoff, ending with
`signature_failed_persistent`. Every signed decision gets one deterministic
tenant-scoped outbox row. The callback POST sends raw canonical JSON with the
decision id, kid, signature and nonce headers; redirects are not followed. Only
2xx succeeds, 408/429 and transport errors retry, redirects/most 4xx are
permanent, and stale rows expire after `delivery_max_age_seconds`. Storage-time
and send-time SSRF checks resolve public IPs, pin the connection and preserve
the original `Host`/TLS SNI; a missing callback URL is a permanent failure with
`CALLBACK_URL_MISSING`.

The bank pulls `GET /bank/sessions/{session_id}/decision` under its API key and
independently verifies `{payload, signature, kid, algorithm}` against the JWKS.
Unavailable, unsigned or expired decisions return `DECISION_NOT_AVAILABLE`. The
applicant calls `GET /client/session/redirect` under the client JWT and receives
a `303` to the exact registered `return_url` with only `session_id` and a
lowercase `outcome`; `GET /client/session` carries the same untrusted hint under
`redirect.redirect_url`. No signature, decision id, internal reason, screening
result or score is disclosed. Audits use `decision_signed`, `signature_failed`,
`signature_failed_persistent`, `decision_delivered`,
`decision_delivery_attempted`, `decision_delivery_failed`,
`decision_delivery_permanent_failure`, `decision_delivery_expired`,
`callback_url_rejected`, `decision_pulled_by_bank` and
`client_redirect_issued`.

Step 11B adds the independent receiver to this flow. The smoke tool registers
the same opaque `client_reference` at `POST /applications` on `mock_bank`, then
provisions the platform bank with a dev-only callback URL. When the real outbox
POSTs the decision, the receiver verifies all six headers, requires its
independently canonicalized bytes to equal the raw body, resolves the kid from
its own JWKS cache, checks the UUIDv5 delivery id and Ed25519 signature, and
stores the PII-free decision. Exact retries are deduplicated; `503` injection
forces outbox retries, and a tampered body with the original signature is
rejected with `401 SIGNATURE_INVALID` without changing the stored outcome. A
`pending_manual_review` pull stays `PENDING_REVIEW` with no payload/signature, so
no signed delivery or redirect signature exists. No receiver data is written to
the platform's tenant-scoped or audit tables.

## AI pipeline dispatch (Step 6)

The `ai` queue is consumed by a dedicated `ai_worker` service; the existing
`worker` handles `default` maintenance tasks and Step 9 automated checks. The
task payload contains no PII,
image bytes or storage paths. Tenancy comes from the persisted case row, and a
missing case or wrong `bank_id` fails loudly. Duplicate deliveries are guarded
by the expected case status and audited as `ai.pipeline.noop`.

`PipelineRunner` executes ordered `Stage` objects and persists each
`StageOutcome` as a `stage_results` row with provider telemetry. A clean pass
may advance the case; an ambiguous result requests manual review; exhausted
retries reject it; a stage crash writes `STAGE_CRASH` and moves the case to
`PENDING_MANUAL_REVIEW`. Infrastructure failures only are retried with manual
backoff (1s, 2s); after the final retry the case fails safe with
`AI_PROCESSING_FAILURE`. Step 6 shipped the framework with
`ID_VERIFICATION_STAGES` empty; Steps 7, 8 and 9 now register their ordered ID,
biometric and automated stages, each committing real stage decisions under the
same fail-safe. Step 9 reuses the runner with external results on `default`.

AI providers receive bytes only; Step 9 providers receive no arguments at all.
Per-case mock scenarios are selected through development-only tables and CLIs;
see `docs/ai-provider-guide.md`. Happy mock OCR
echoes the entered case fields through an in-process mock-only context, never
through a provider argument, and extracted values are never persisted in stage
results.

## Rate limits (Redis fixed windows)

| Scope | Setting | Applies to |
| --- | --- | --- |
| API key id | `API_KEY_MAX_REQUESTS` / `API_KEY_RATE_WINDOW_SECONDS` | `/bank/*` |
| Client IP | `LAUNCH_REDEEM_MAX_FAILURES` / `LAUNCH_REDEEM_WINDOW_SECONDS` | `/client/session/redeem` |
| Session id | `PERSONAL_INFO_MAX_ATTEMPTS` / `PERSONAL_INFO_ATTEMPT_WINDOW_SECONDS` | `/client/personal-info` |
| Session id and client IP | `ID_UPLOAD_MAX_REQUESTS` / `ID_UPLOAD_WINDOW_SECONDS` | `/client/id-document` (both windows must allow) |
| Session id and client IP | `SELFIE_UPLOAD_MAX_REQUESTS` / `SELFIE_UPLOAD_WINDOW_SECONDS` | `/client/selfie` (both windows must allow) |

Exceeding a limit returns `RATE_LIMITED` (HTTP 429). Failed API-key uses are
audited as `api_key_used_failed` without recording the key material.

## Audit actions added in Steps 4–9

Step 4: `bank_session_created`, `launch_token_redeemed`,
`launch_token_rejected`, `consent_accepted`, `consent_declined`,
`personal_info_rejected_validation`, `personal_info_accepted`, `case_created`,
`session_expired`, `national_id_attempt_limit_exceeded`, `api_key_created`,
`api_key_revoked`, `api_key_used_failed`.

Step 5: `id_document_uploaded`, `id_document_rejected_invalid`,
`id_document_superseded`, `document_accessed`, `document_orphan_deleted`,
`retry_limit_exceeded`.

Step 6: `ai.stage.started`, `ai.stage.completed`, `ai.stage.failed`,
`ai.pipeline.noop`; Step 6.1 adds `case.redispatch_queued` and
`case.redispatch_limit_exceeded`.

Step 7: `id_stage_started`, `image_quality_passed`, `image_quality_failed`,
`ocr_passed`, `ocr_failed`, `data_comparison_passed`,
`data_comparison_mismatch`, `data_correction_submitted`,
`forgery_check_passed`, `forgery_check_suspicious`, `portrait_extracted`,
`portrait_not_found`, `id_verification_passed`,
`id_verification_manual_review`, `id_verification_resubmission_required`,
`total_upload_limit_exceeded`.

Step 8: `biometric_started`, `selfie_document_uploaded`, `selfie_document_rejected_invalid`,
`selfie_document_superseded`, `biometric_total_upload_limit_exceeded`,
`biometric_stage_started`, `selfie_quality_passed`, `selfie_quality_failed`,
`liveness_passed`, `liveness_failed`, `face_match_passed`, `face_match_failed`,
`biometric_result_passed`, `biometric_result_failed`,
`biometric_verification_passed`, `biometric_verification_manual_review`,
`biometric_verification_resubmission_required`, `biometric_automated_handoff`,
`reviewer_resubmission_no_retry` and reused `retry_limit_exceeded`.

Step 9: `automated_verification_started`, `completeness_passed`,
`completeness_incomplete`, `blacklist_screened_clear`, `blacklist_match`,
`blacklist_unavailable`, `government_check_passed`,
`government_identity_mismatch`, `government_record_not_found`,
`government_unavailable`, `government_verification_failed`,
`external_call_retried`, `automated_checks_passed`,
`automated_verification_manual_review` and `automated_verification_rejected`.
Generic `ai.stage.*`, `ai.pipeline.noop` and watchdog actions are reused; Step 9
metadata contains no personal data.

Step 10: `decision_started`, `decision_scored`, `decision_verified`,
`decision_manual_review` and `decision_delivery_queued`. Step 11A adds
`decision_signed`, `signature_failed`, `signature_failed_persistent`,
`decision_delivered`, `decision_delivery_attempted`, `decision_delivery_failed`,
`decision_delivery_permanent_failure`, `decision_delivery_expired`,
`callback_url_rejected`, `decision_pulled_by_bank` and
`client_redirect_issued`. Metadata contains only
outcomes, scores, stable codes, labels, ids and the queue/transport name.

Metadata contains identifiers, version/key-version labels, status/reason codes,
notice version/hash and language only — never PII, filenames or secrets. The
orphan-cleanup event uses the SHA-256 of the storage key as `target_id` because
`AuditLog.target_id` is a 64-character column.

## Example end-to-end flow

Provision a bank and one API key (the key is shown exactly once):

```bash
python -m app.modules.banks.cli create-bank \
  --name "Bank A" --code BKA \
  --allowed-redirect-url "https://bank-a.example/return" \
  --callback-url "https://bank-a.example/callback" --default-language ar

python -m app.modules.banks.cli create-api-key --bank-id <bank-id> --label bank-a
```

Then drive the client flow:

```bash
# 1. Bank app creates a session.
curl -s -X POST http://localhost:8000/bank/sessions \
  -H 'Content-Type: application/json' -H "X-API-Key: <raw-key>" \
  -d '{"client_reference":"app-123","return_url":"https://bank-a.example/return","language":"ar"}'

# 2. Client redeems the single-use launch token.
curl -s -X POST http://localhost:8000/client/session/redeem \
  -H 'Content-Type: application/json' \
  -d '{"launch_token":"<launch-token>"}'

# 3. Client reads the current notice, then records consent.
curl -s 'http://localhost:8000/client/consent-notice?lang=ar'
curl -s -X POST http://localhost:8000/client/consent \
  -H 'Content-Type: application/json' -H "Authorization: Bearer <client-jwt>" \
  -d '{"decision":"accepted","notice_version":"2026-01"}'

# 4. Client submits personal information and receives a case id.
curl -s -X POST http://localhost:8000/client/personal-info \
  -H 'Content-Type: application/json' -H "Authorization: Bearer <client-jwt>" \
  -d '{"full_name":"Ahmed Mohamed","date_of_birth":"1995-05-01",
       "address":"12 Nile Street, Cairo","national_id":"29505011412379","gender":"male"}'

# 5. Client uploads the ID front (single multipart field "file").
curl -s -X POST http://localhost:8000/client/id-document \
  -H "Authorization: Bearer <client-jwt>" \
  -F 'file=@/path/to/id-front.png;type=image/png'

# 6. Client polls progress (current step, retries, document flags, error codes).
curl -s http://localhost:8000/client/session -H "Authorization: Bearer <client-jwt>"

# 7. After ID verification passes, start biometric capture (idempotent).
curl -s -X POST http://localhost:8000/client/biometric/start \
  -H "Authorization: Bearer <client-jwt>"

# 8. Upload one selfie; it drives liveness and face match.
curl -s -X POST http://localhost:8000/client/selfie \
  -H "Authorization: Bearer <client-jwt>" \
  -F 'file=@/path/to/selfie.png;type=image/png'

# 9. Poll biometric stage, failure codes, attempts and required_action.
curl -s http://localhost:8000/client/session -H "Authorization: Bearer <client-jwt>"

# 10. After the backend-triggered automated checks, poll only the stage name
#     and generic outcome; no client endpoint starts Step 9 or Step 10.
curl -s http://localhost:8000/client/session -H "Authorization: Bearer <client-jwt>"

# 11. After the backend-triggered decision, poll again. A clean result is only
#     verification_outcome = "VERIFIED"; scores and reasons stay internal.
curl -s http://localhost:8000/client/session -H "Authorization: Bearer <client-jwt>"

# 12. The bank app pulls the signed decision; the applicant is redirected to
#     the registered return URL with only the opaque signed-status envelope.
curl -s http://localhost:8000/bank/sessions/<session-id>/decision -H "X-API-Key: <raw-key>"
curl -s -o /dev/null -D - http://localhost:8000/client/session/redirect \
  -H "Authorization: Bearer <client-jwt>"
```

## Manual review deviations

Manual review is an out-of-diagram side flow entered from ID, biometric,
automated-check, decision and signing outcomes. Entering review creates a
tenant-scoped task and polling notification in the same transaction. Reviewer
approval first performs a new blacklist screen. An ID override resumes at
biometric start, a biometric override dispatches automated checks after commit,
and later origins produce or re-sign a reviewer-sourced decision. Reject
produces a signed `MANUAL_REJECTION`. A requested resubmission returns to its
ID or biometric step without consuming an attempt. Client responses remain
generic and expose no review reason or reviewer action.
