# Requirements traceability

Status terms: **Implemented** means backend code/contract is present; **Partial**
means the backend portion exists but a user-facing or operational part is
missing; **Mocked** means only deterministic fixtures are exercised; **Not
measurable** means this repository has no valid measurement; **Not done** means
no implementation was found. Evidence is a module, endpoint, test module, or
recorded smoke in `docs/PROGRESS.md`.

## User requirements

| ID | Status | Evidence and boundary |
| --- | --- | --- |
| UR-1 | Partial | `POST /bank/sessions`, one-time `POST /client/session/redeem`; no mobile app UI. |
| UR-2 | Partial | `GET /client/consent-notice`, `POST /client/consent`; bilingual backend notice, UI absent. |
| UR-3 | Partial | `POST /client/personal-info`, `app/modules/client/service.py`; applicant form UI absent. |
| UR-4 | Partial | `POST /client/id-document`, image validation and stable errors; camera/UI absent and OCR mocked. |
| UR-5 | Partial | `POST /client/biometric/start`, `POST /client/selfie`; capture instructions exist, app UI absent. |
| UR-6 | Partial | `GET /client/session` includes current step/action/progress; no UI. |
| UR-7 | Partial | Signed decisions, bank pull and generic redirect; no app UI and quick result is not guaranteed. |
| UR-8 | Partial (deliberate deviation) | Recoverable failures expose stable codes/actions; internal screening reasons stay generic to prevent tipping-off (`app/core/disclosure.py`, `tests/test_security_log_capture.py`). |
| UR-9 | Partial | English/Arabic notices and language selection; no smartphone UI. |
| UR-10 | Implemented | Encrypted PII/files, blind index and audit (`app/core/crypto.py`, `app/storage/`, `tests/test_encrypted_types.py`, `tests/test_storage.py`). |
| UR-11 | Partial | Reviewer auth/RBAC and `/review/*` API; no dashboard UI. |
| UR-12 | Partial | `GET /review/cases` supports filter/sort/pagination/search; reviewer dashboard UI absent. |
| UR-13 | Partial | `GET /review/cases/{case_id}` builds submitted/OCR comparison; visual highlight UI absent. |
| UR-14 | Partial | Reviewer document route serves allowed ID/portrait/selfie bytes and audits access; image UI absent. |
| UR-15 | Partial | Reviewer detail includes scores, stage telemetry and reasons; accuracy unmeasured and UI absent. |
| UR-16 | Partial | Approve/reject/resubmission require encrypted justification (`tests/test_review.py`); no reviewer UI. |
| UR-17 | Partial | Notifications/read receipts exist; reviewer polls and no push/UI is included. |
| UR-18 | Partial | `GET /review/my-decisions` is reviewer-scoped; dashboard history UI absent. |
| UR-19 | Partial | Bank API-key auth, session creation and bank-scoped access; bank onboarding UI absent. |
| UR-20 | Implemented | Ed25519 decisions, JWKS and bank pull (`tests/test_step11_signed_delivery.py`, `tests/test_step11b_mock_bank.py`). |
| UR-21 | Implemented | Tenant guards and bank-scoped queries (`tests/test_tenancy.py`, `tests/test_review.py`). |

## Non-functional requirements

| ID | Status | Evidence and boundary |
| --- | --- | --- |
| NFR-1 | Not measurable | No client pages or 4G browser timing data. |
| NFR-2 | Not measurable | Image quality is mocked; no end-user feedback timing. |
| NFR-3 | Not measurable | OCR is mocked; no real OCR latency. |
| NFR-4 | Not measurable | Forgery stage is mocked; no real model latency. |
| NFR-5 | Not measurable | Liveness/face match are mocked; no real model latency. |
| NFR-6 | Partial | Historical mock-AI N=10 run was under 60 seconds (`docs/PROGRESS.md`); not rerun this session and says nothing about real models. |
| NFR-7 | Not measurable | No reviewer dashboard or measured query latency. |
| NFR-8 | Partial | Historical mock-AI N=10 load record passed; no current live concurrency run. |
| NFR-9 | Implemented | Dedicated AI queue/worker (`app/workers/celery.py`, `ai_worker` Compose service). |
| NFR-10 | Implemented | Heavy work is asynchronous and progress is exposed by `GET /client/session`. |
| NFR-10 accuracy targets | Not measurable | OCR ID number ≥95%, OCR name/address ≥90%, face TAR ≥95% at FAR ≤1%, liveness attack detection ≥90% with ≤10% false rejection, and forgery ≥85% cannot be measured with mocks. |
| NFR-11 | Not measurable | No 99% availability observation or production deployment evidence. |
| NFR-12 | Implemented | Fail-safe pipeline/manual review (`tests/test_step6_pipeline.py`, `tests/test_step6_watchdog.py`). |
| NFR-13 | Partial | Watchdog, retries and review fallback exist; no user disconnect/resume measurement. |
| NFR-14 | Partial | Backup/restore was documented passing earlier; four-hour RTO is not a measured guarantee. |
| NFR-15 | Not done | No responsive UI/browser compatibility evidence. |
| NFR-16 | Partial | English/Arabic notices and language selection exist; no localized app screens. |
| NFR-17 | Not measurable | No first-time user UI or completion-time study. |
| NFR-18 | Partial | Stable API error/action codes and localized guidance are documented; UI messages are not implemented here. |
| NFR-19 | Partial | Callback TLS/SSRF handling exists; production ingress/TLS deployment is not verified. |
| NFR-20 | Implemented | Encrypted database fields and envelope-encrypted storage (`tests/test_encrypted_types.py`, `tests/test_storage.py`). |
| NFR-21 | Implemented | Password hashing/JWT auth (`tests/test_auth.py`, `tests/test_hardening.py`). |
| NFR-22 | Partial | Validation, security headers and rate limits exist; full UI XSS/CSRF and deployment controls are not established. |
| NFR-23 | Partial | Consent, minimization, encryption and retention exist; legal compliance certification is not claimed. |
| NFR-24 | Implemented | Replaceable provider interfaces/registry exist; only mocks are registered. |
| NFR-25 | Implemented | Per-bank scoring configuration and optimistic version checks (`app/modules/admin/config.py`). |
| NFR-26 | Implemented | Code/docs are versioned; history is recorded in `docs/PROGRESS.md`. |

### Deliberate deviations

- Blacklist screening precedes government lookup to avoid querying government
  for an already-known hit; this is the documented Activity Diagram 4 deviation.
- Manual review is an out-of-diagram route for ambiguous/error/signing cases.
- UR-8 is only partly satisfied by design: recoverable errors have stable codes
  and generic next actions, while internal screening reasons remain hidden.
