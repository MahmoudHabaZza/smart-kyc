# Flow mapping (Step 6: bank app → client → case → ID upload → AI queue)

This document is the contract between the frontend, the bank's own app and the
backend. Status names and DB values are also listed in `docs/status-mapping.md`.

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
| `POST` | `/client/session/redeem` | None (public, IP-limited) | Atomically consume a single-use launch token and issue a client JWT |
| `GET` | `/client/session` | Client JWT | Poll session/case status, current step, retry counters, ID-document progress and stable error codes |
| `GET` | `/client/consent-notice?lang=ar` (or `en`) | None | Return the current versioned notice and its content hash |
| `POST` | `/client/consent` | Client JWT | Record `accepted`/`declined` against a notice version |
| `POST` | `/client/personal-info` | Client JWT | Validate, encrypt and persist PII; create the case in one transaction |
| `POST` | `/client/id-document` | Client JWT | Upload one ID-front image as multipart field `file` |

All errors use `{"error": {"code", "message", "details"}}`. Personal-information
validation details contain `{"errors": [{"field": ..., "code": ...}]}` with the
field codes from `FieldErrorCode` in `app/core/errors.py`; `INVALID_FILE`
details contain `reason_code` and `attempts_remaining`.

## Frontend step mapping

`GET /client/session` returns `current_step` computed from `SessionStatus`,
with one case-status override after an upload:

| Session status | Case status | `current_step` |
| --- | --- | --- |
| `initiated`, `consumed`, `consent_pending` | — | `consent` |
| `consented` | — | `personal_info` |
| `personal_info_submitted`, `linked_to_case` | any except `id_verification_in_progress` | `id_verification` |
| `linked_to_case` | `id_verification_in_progress` | `id_verification_in_progress` |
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
session becomes `rejected` and an **unsigned** `Decision` is stored with
`session_id` and `case_id = NULL`. Signing and delivery are later steps.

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
stores an unsigned `Decision` with reason `RETRY_LIMIT_EXCEEDED`, and audits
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

## AI pipeline dispatch (Step 6)

The `ai` queue is consumed by a dedicated `ai_worker` service; the existing
`worker` handles `default` maintenance tasks. The task payload contains no PII,
image bytes or storage paths. Tenancy comes from the persisted case row, and a
missing case or wrong `bank_id` fails loudly. Duplicate deliveries are guarded
by the expected case status and audited as `ai.pipeline.noop`.

`PipelineRunner` executes ordered `Stage` objects and persists each
`StageOutcome` as a `stage_results` row with provider telemetry. A clean pass
may advance the case; an ambiguous result requests manual review; exhausted
retries reject it; a stage crash writes `STAGE_CRASH` and moves the case to
`PENDING_MANUAL_REVIEW`. Infrastructure failures only are retried with manual
backoff (1s, 2s); after the final retry the case fails safe with
`AI_PROCESSING_FAILURE`. `ID_VERIFICATION_STAGES` is intentionally empty in
Step 6, so the dispatched task currently commits the unchanged status — no
business decision is made.

Providers receive bytes only. Per-case mock scenarios are selected through a
development-only table and CLI; see `docs/ai-provider-guide.md`. Happy mock OCR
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

Exceeding a limit returns `RATE_LIMITED` (HTTP 429). Failed API-key uses are
audited as `api_key_used_failed` without recording the key material.

## Audit actions added in Steps 4–5

Step 4: `bank_session_created`, `launch_token_redeemed`,
`launch_token_rejected`, `consent_accepted`, `consent_declined`,
`personal_info_rejected_validation`, `personal_info_accepted`, `case_created`,
`session_expired`, `national_id_attempt_limit_exceeded`, `api_key_created`,
`api_key_revoked`, `api_key_used_failed`.

Step 5: `id_document_uploaded`, `id_document_rejected_invalid`,
`id_document_superseded`, `document_accessed`, `document_orphan_deleted`,
`retry_limit_exceeded`.

Step 6: `ai.stage.started`, `ai.stage.completed`, `ai.stage.failed`,
`ai.pipeline.noop`.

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

# 6. Client polls progress (current step, retries, document flag, error codes).
curl -s http://localhost:8000/client/session -H "Authorization: Bearer <client-jwt>"
```
