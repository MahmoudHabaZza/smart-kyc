# Flutter and web client guide

This guide describes the API contract present in `docs/openapi.json` and
`app/modules/client/router.py`. It is a backend contract; this repository does
not contain a Flutter or web UI. Replace every example identifier and name with
test data in development. Never put a bank API key in a mobile app.

## Base URL and authentication

- Set one API base URL per environment. Android emulator to a host API:
  `http://10.0.2.2:8000`. A physical device needs a host LAN address reachable
  from the phone; a managed HTTPS tunnel is useful when the phone is off-LAN.
- Browser clients must send their exact origin in backend
  `CORS_ALLOWED_ORIGINS`. Native Flutter HTTP clients do not use browser CORS,
  but still need network reachability and TLS in deployed environments.
- The bank backend creates a session with its `X-API-Key`. The mobile client
  receives only the launch URL/token and never receives that bank credential.
- Redeem the launch token once. Send the returned client bearer token on later
  `/client/*` calls. Keep it in platform secure storage and clear it after the
  session is terminal or expires.

## Applicant journey

### 1. Bank starts the application

Bank server request:

```http
POST /bank/sessions
X-API-Key: {{bankApiKey}}
Content-Type: application/json

{"client_reference":"demo-customer-001","return_url":"https://bank.example.test/ekyc-return","language":"en"}
```

The bank server receives `session_id`, one-time `launch_token`, `launch_url`,
`expires_at`, `status`, and `reused`. It passes the launch URL to the bank app
over its authenticated bank channel. The launch token is a bearer credential;
do not put it in analytics or logs.

```json
{"session_id":"11111111-1111-4111-8111-111111111111","launch_token":"{{oneTimeLaunchToken}}","launch_url":"https://verify.example.test/start","expires_at":"2030-01-01T12:00:00Z","status":"initiated","reused":false}
```

### 2. Open verification and redeem

Open the returned URL in an external browser or an isolated WebView. The backend
does not ship the applicant UI. The frontend obtains the one-time launch token
from the launch flow and sends:

```http
POST /client/session/redeem
Content-Type: application/json

{"launch_token":"{{oneTimeLaunchToken}}"}
```

Response shape: `access_token`, `token_type`, `expires_in`, `session_id`. Use
`Authorization: Bearer {{clientAccessToken}}` for subsequent client endpoints.

```json
{"access_token":"{{clientAccessToken}}","token_type":"bearer","expires_in":900,"session_id":"11111111-1111-4111-8111-111111111111"}
```

### 3. Explain consent and record a choice

`GET /client/consent-notice?lang=en` (or `lang=ar`) returns `version`,
`language`, `text`, and `content_hash`. Render the returned text as supplied and
bind the choice to its version:

```json
{"version":"{{noticeVersion}}","language":"en","text":"{{localized notice text}}","content_hash":"{{notice content hash}}"}
```

```http
POST /client/consent
Authorization: Bearer {{clientAccessToken}}
Content-Type: application/json

{"decision":"accepted","notice_version":"{{notice.version}}"}
```

`decision` is `accepted` or `declined`. A decline is final for that session;
show a neutral completion screen and return to the bank app. Do not describe
verification checks in that screen.

```json
{"session_id":"11111111-1111-4111-8111-111111111111","decision":"accepted","session_status":"consented","idempotent":false,"return_url":null}
```

### 4. Submit personal information and correct mismatches

```http
POST /client/personal-info
Authorization: Bearer {{clientAccessToken}}
Content-Type: application/json

{"full_name":"Synthetic Example","date_of_birth":"2000-01-01","address":"1 Example Street, Cairo","national_id":"30001010100011","gender":"male"}
```

`date_of_birth` is an ISO date. The national ID must contain 14 digits and its
encoded date, governorate and gender must agree with the submitted fields. The
example value is synthetic and structurally valid; this is not a checksum or
identity proof. Success returns `session_id`, `case_id`, `case_status`, masked
`national_id_masked`, `next_step`, and a generic `message`.

```json
{"session_id":"11111111-1111-4111-8111-111111111111","case_id":"22222222-2222-4222-8222-222222222222","case_status":"ready_for_id_verification","national_id_masked":"30??????????11","next_step":"id_verification","message":"Personal information recorded."}
```

When the UI has editable details to correct, submit the complete corrected
payload to `POST /client/personal-info/correction`. The response also includes
`changed_fields`. Render only the user-editable fields returned by the API;
never display OCR internals or inferred provider reasons.

```json
{"session_id":"11111111-1111-4111-8111-111111111111","case_id":"22222222-2222-4222-8222-222222222222","case_status":"ready_for_id_verification","national_id_masked":"30??????????11","next_step":"id_verification","changed_fields":["address"]}
```

### 5. Photograph and upload the ID

Send one multipart field named `file` to `POST /client/id-document`. The API
checks bytes and image dimensions, normalizes the image and stores encrypted
content. It ignores the client filename and MIME claim. On `INVALID_FILE`,
show the generic file guidance below and allow a new image while attempts
remain. Successful response fields are `document_id`, `case_id`, `case_status`,
`version`, `checksum_sha256`, `duplicate_document_hash`, and `next_step`.

```json
{"document_id":"33333333-3333-4333-8333-333333333333","case_id":"22222222-2222-4222-8222-222222222222","case_status":"id_verification_in_progress","version":1,"checksum_sha256":"{{content checksum}}","duplicate_document_hash":false,"next_step":"id_verification_in_progress"}
```

### 6. Start biometric capture and upload a selfie

When `current_step=biometric_start` (and `required_action=START_BIOMETRIC`),
call `POST /client/biometric/start`. This applies to every active session that
reaches biometric start. Render its `capture_instructions` and
`attempts_remaining`. The instructions are stable codes; localize them in the
app. Upload the selfie as multipart field `file` to `POST /client/selfie`. A
successful response includes `document_id`, `case_id`, `case_status`, `version`,
`duplicate_selfie_hash`, `selfie_equals_id_image`, and `next_step`. These
duplicate/equality flags are informational; the client should not decide the
outcome from them.

```json
{"case_id":"22222222-2222-4222-8222-222222222222","case_status":"biometric_awaiting_selfie","capture_instructions":["CAPTURE_ONE_CLEAR_FACE_SELFIE","LOOK_STRAIGHT_AT_CAMERA","ENSURE_EVEN_LIGHTING","REMOVE_FACE_COVERINGS"],"attempts_remaining":{"selfie_quality":3,"liveness_face_match":3},"idempotent":false}
```

```json
{"document_id":"44444444-4444-4444-8444-444444444444","case_id":"22222222-2222-4222-8222-222222222222","case_status":"biometric_verification_in_progress","version":1,"checksum_sha256":"{{content checksum}}","duplicate_selfie_hash":false,"selfie_equals_id_image":false,"next_step":"biometric_verification_in_progress"}
```

### 7. Poll progress

Poll `GET /client/session` every **2–3 seconds** while an automated step is in
progress, back off while the app is backgrounded, and stop polling after a
terminal outcome or session expiry. This interval is a frontend recommendation,
not a measured latency guarantee.

The response contract is:

| Field | Client use |
| --- | --- |
| `session_id`, `session_status`, `case_status` | Identify lifecycle; case status is null before case creation. |
| `current_step` | Select the screen/state below. |
| `retry_counters_remaining` | Remaining attempts by stage; show only actionable retry guidance. |
| `id_document_uploaded`, `id_document_version` | ID upload state/version. |
| `last_error_codes` | Stable upload/API error codes; localize through the table below. |
| `id_current_stage`, `id_failure_codes`, `id_mismatched_fields` | ID progress and editable field names; do not infer a hidden decision reason. |
| `biometric_current_stage`, `biometric_failure_codes`, `biometric_attempts_remaining`, `total_selfie_uploads` | Selfie progress and remaining attempts. |
| `automated_current_stage` | Generic automated-progress indicator only. |
| `verification_outcome` | `NONE`, `VERIFIED`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`. |
| `required_action` | `UPLOAD_NEW_ID_IMAGE`, `CORRECT_PERSONAL_DATA`, `CAPTURE_NEW_SELFIE`, `START_BIOMETRIC`, `WAIT`, or `NONE`. |
| `total_uploads_remaining` | Remaining total ID uploads. |
| `expires_at` | Stop the flow and ask the user to restart through the bank if expired. |
| `return_url`, `redirect` | Registered return information; the redirect is only a navigation hint. |

Synthetic progress response:

```json
{"session_id":"11111111-1111-4111-8111-111111111111","session_status":"linked_to_case","case_status":"biometric_verification_in_progress","current_step":"biometric_verification_in_progress","retry_counters_remaining":{"file_upload":3,"image_quality":3,"ocr":3,"data_comparison":3,"forgery_check":3,"selfie_upload":3,"liveness_face_match":3},"id_document_uploaded":true,"id_document_version":1,"last_error_codes":[],"id_current_stage":"id_verification_passed","id_failure_codes":[],"id_mismatched_fields":[],"biometric_current_stage":"liveness","biometric_failure_codes":[],"biometric_attempts_remaining":{"selfie_quality":3,"liveness_face_match":3},"automated_current_stage":null,"verification_outcome":"NONE","total_selfie_uploads":1,"required_action":"WAIT","total_uploads_remaining":5,"expires_at":"2030-01-01T12:00:00Z","return_url":"https://bank.example.test/ekyc-return","redirect":null}
```

### Screen/state mapping

| `current_step` or outcome | Screen/action |
| --- | --- |
| `consent` | Localized notice and accept/decline controls. |
| `personal_info` | Personal information form. |
| `id_verification` | ID camera/upload and correction form when requested. |
| `id_verification_in_progress` | Progress screen; poll. |
| `selfie_capture` | Instructions from biometric start, selfie capture/upload. |
| `biometric_verification_in_progress` | Progress screen; poll. |
| `verification_in_progress` | Generic progress screen; do not identify external checks or scores. |
| `pending_manual_review` case / `PENDING_REVIEW` outcome | Neutral “review in progress” screen; no reason or time promise. |
| `completed` / `VERIFIED` | Generic verified completion; let the bank server confirm its signed result. |
| `rejected` / `VERIFICATION_REJECTED` | Generic unsuccessful completion; return to the bank without internal reason. |
| `cancelled` | Consent-declined completion. |
| `expired` | Session-expired screen with a safe route back to the bank. |

### Redirect back to the bank

The `GET /client/session/redirect` endpoint sends a `303` to the registered
return URL. That URL may receive only `session_id` and lowercase generic
`outcome` (`verified`, `rejected`, `pending_review`, or `cancelled`). Treat
both query values as untrusted navigation hints. Never use the redirect as proof
of identity or authorization. The bank server must pull the final decision and
verify its Ed25519 signature before it treats the case as final.

## Client-facing error and action localization

These messages are intentionally generic. Preserve the stable code for support
and localization, but do not infer or show internal screening, scoring, or
provider reasons. Field-level codes arrive inside validation details; file
reason codes arrive under `INVALID_FILE.details.reason_code`.

| Stable code(s) | English | العربية |
| --- | --- | --- |
| `VALIDATION_ERROR`, `REQUIRED` | Check the highlighted fields and try again. | راجع الحقول المحددة ثم حاول مرة أخرى. |
| `REQUEST_ERROR`, `METHOD_NOT_ALLOWED`, `UNAUTHORIZED`, `FORBIDDEN`, `CONFLICT`, `INTERNAL_ERROR` | We could not complete that request. Return to the current screen or try again shortly. | تعذر إكمال الطلب. ارجع إلى الشاشة الحالية أو حاول مرة أخرى بعد قليل. |
| `NAME_FORMAT`, `NAME_LENGTH` | Enter your name using the requested format. | اكتب اسمك بالتنسيق المطلوب. |
| `DOB_FORMAT`, `DOB_FUTURE`, `DOB_UNDERAGE` | Check your date of birth and try again. | راجع تاريخ الميلاد ثم حاول مرة أخرى. |
| `ADDRESS_LENGTH` | Check the address length and try again. | راجع طول العنوان ثم حاول مرة أخرى. |
| `GENDER_FORMAT` | Choose one of the available options. | اختر أحد الخيارات المتاحة. |
| `NATIONAL_ID_LENGTH`, `NATIONAL_ID_DIGITS`, `NATIONAL_ID_CENTURY`, `NATIONAL_ID_DATE`, `NATIONAL_ID_FUTURE_DATE`, `NATIONAL_ID_GOVERNORATE` | Check the ID number and the matching personal details. | راجع الرقم القومي والبيانات الشخصية المطابقة. |
| `NATIONAL_ID_DOB_MISMATCH`, `NATIONAL_ID_GENDER_MISMATCH` | Check that the ID number matches your personal details. | تأكد من تطابق الرقم القومي مع بياناتك الشخصية. |
| `INVALID_NATIONAL_ID` | Check the ID number and try again. | راجع الرقم القومي ثم حاول مرة أخرى. |
| `CONSENT_REQUIRED` | Please choose whether to continue. | يرجى اختيار المتابعة أو الرفض. |
| `CONSENT_DECISION_CONFLICT`, `PERSONAL_INFO_CONFLICT` | This step is already complete. Return to the current screen. | اكتملت هذه الخطوة بالفعل. ارجع إلى الشاشة الحالية. |
| `SESSION_INVALID`, `SESSION_CONSUMED`, `SESSION_NOT_READY` | This session cannot continue from this screen. Return to the bank and restart. | لا يمكن متابعة هذه الجلسة من هذه الشاشة. ارجع إلى البنك وابدأ من جديد. |
| `SESSION_EXPIRED` | This session has expired. Return to the bank to start again. | انتهت صلاحية الجلسة. ارجع إلى البنك للبدء من جديد. |
| `INVALID_LANGUAGE` | Choose English or Arabic and try again. | اختر العربية أو الإنجليزية ثم حاول مرة أخرى. |
| `RATE_LIMITED` | Please wait a moment before trying again. | انتظر قليلاً قبل المحاولة مرة أخرى. |
| `NOT_FOUND` | We could not find this session. Return to the bank for help. | لم نتمكن من العثور على الجلسة. ارجع إلى البنك للمساعدة. |
| `INVALID_FILE` with reason `REQUIRED` | Choose a photo before continuing. | اختر صورة قبل المتابعة. |
| `TOO_LARGE`, `UNSUPPORTED_FORMAT`, `CORRUPT`, `ANIMATED`, `DIMENSIONS_INVALID`, `PIXELS_EXCEEDED`, `ASPECT_RATIO_INVALID` | Use a clear, supported image and try again. | استخدم صورة واضحة ومدعومة ثم حاول مرة أخرى. |
| `INVALID_FILE` | We could not use that photo. Choose a clear, supported image and try again. | لم نتمكن من استخدام الصورة. اختر صورة واضحة ومدعومة ثم حاول مرة أخرى. |
| `IMAGE_BLURRY`, `IMAGE_TOO_DARK`, `DOCUMENT_NOT_VISIBLE`, `DOCUMENT_INCOMPLETE`, `LOW_RESOLUTION`, `OCR_INSUFFICIENT`, `OCR_FIELD_MISSING`, `OCR_NATIONAL_ID_INVALID`, `ID_PORTRAIT_NOT_FOUND` | Retake the ID photo with the full card in focus and even lighting. | أعد تصوير البطاقة كاملة بوضوح وإضاءة متوازنة. |
| `DATA_MISMATCH`, `DATA_MISMATCH_PERSISTENT` | Review the highlighted details and correct them if needed. | راجع البيانات المحددة وصححها عند الحاجة. |
| `FORGERY_SUSPECTED` | We could not complete this photo check. Follow the next step shown. | تعذر إكمال فحص الصورة. اتبع الخطوة التالية المعروضة. |
| `TOTAL_UPLOAD_LIMIT_EXCEEDED`, `RETRY_LIMIT_EXCEEDED` | No more attempts are available in this session. Return to the bank for help. | لا تتوفر محاولات أخرى في هذه الجلسة. ارجع إلى البنك للمساعدة. |
| `BIOMETRIC_NOT_ALLOWED`, `ID_VERIFICATION_REQUIRED` | Complete the previous step before taking a selfie. | أكمل الخطوة السابقة قبل التقاط صورة شخصية. |
| `SELFIE_NO_FACE`, `SELFIE_FACE_NOT_VISIBLE`, `SELFIE_LOW_RESOLUTION`, `SELFIE_TOO_DARK`, `SELFIE_BLURRY`, `SELFIE_FACE_OFF_CENTER`, `SELFIE_QUALITY_INSUFFICIENT`, `LIVENESS_SUSPECTED`, `LIVENESS_UNCERTAIN`, `FACE_NOT_DETECTED`, `FACE_MISMATCH`, `FACE_MATCH_AMBIGUOUS` | Retake the selfie following the on-screen instructions. | أعد التقاط الصورة الشخصية مع اتباع التعليمات على الشاشة. |
| `AI_PROCESSING_FAILURE` | We could not finish this step yet. Wait or follow the next action shown. | تعذر إكمال هذه الخطوة الآن. انتظر أو اتبع الإجراء التالي المعروض. |
| `SERVICE_UNAVAILABLE`, `DATABASE_UNAVAILABLE`, `REDIS_UNAVAILABLE` | The service is temporarily unavailable. Please try again shortly. | الخدمة غير متاحة مؤقتاً. حاول مرة أخرى بعد قليل. |

`required_action` localization:

| Code | English | العربية |
| --- | --- | --- |
| `UPLOAD_NEW_ID_IMAGE` | Upload a new ID photo. | ارفع صورة جديدة للبطاقة. |
| `CORRECT_PERSONAL_DATA` | Review and correct your details. | راجع بياناتك وصححها. |
| `CAPTURE_NEW_SELFIE` | Take a new selfie. | التقط صورة شخصية جديدة. |
| `START_BIOMETRIC` | Continue to selfie verification. | تابع إلى التحقق بالصورة الشخصية. |
| `WAIT` | Verification is in progress. | جارٍ التحقق. |
| `NONE` | No action is needed right now. | لا يلزم إجراء الآن. |

## Mock bank and result display

The development-only `mock_bank` receiver exposes `GET /health`,
`POST /applications`, `POST /webhook`, `GET /decisions`, and
`GET /decisions/{session_id}`. A demo bank backend registers an opaque client
reference with `POST /applications`. That call creates a fresh platform
session and returns the existing application fields plus `session_id`,
`expires_at`, and an absolute `verification_url` for the client web app. The
URL combines `MOCK_BANK_CLIENT_WEB_URL` with the platform's relative
`/client/redeem?token=...` path. The launch token is single-use and short-lived;
open it promptly and never log it. The receiver reads a received signed
decision from `GET /decisions/{session_id}`. `/health` is for service readiness
only. It verifies signatures independently and stores the canonical payload,
signature and verification metadata. Real banks use their own client web base
URL to make an absolute launch link from the relative platform path.

The mobile app must never contain the bank API key: a mobile binary can be
inspected and the key authorizes bank-scoped session creation and decision
access. The bank server owns that key, creates the session, and launches the
verification page in a browser or WebView. Use a registered HTTPS return URL
and app/universal-link handling for return navigation. The redirect is not a
decision.

For a demo, the bank-side app/backend may display verified, rejected, pending
review or cancelled only after the bank-side receiver has verified the signed
decision. Pending review has no final signed payload and remains pending. A
production bank should validate the signature/payload itself or rely on its
trusted bank backend. Do not let an applicant app query the receiver as an
authorization shortcut.

## Reviewer dashboard

Reviewer endpoints use a platform bearer token for a `bank_reviewer`; the bank
scope comes from the persisted reviewer account, not a request parameter.

| Endpoint | Request/query | Response/use |
| --- | --- | --- |
| `GET /review/cases` | `status`, `reason_code`, `origin`, `created_from`, `created_to`, `search`, `sort`, `offset`, `limit` | `{items, offset, limit}`; search is exact UUID/client reference/national ID lookup, and national ID is masked. |
| `GET /review/cases/{case_id}` | Case UUID | Submitted/OCR comparison, stage telemetry, score/config snapshot, risks, documents and allowed actions. This is privileged reviewer data. |
| `GET /review/cases/{case_id}/documents/{document_id}/content` | Case and document UUID | Image bytes for permitted ID front, extracted portrait or selfie; no-store/nosniff and audited. |
| `POST /review/cases/{case_id}/approve` | `{"justification":"At least ten characters."}` | Action result and decision information; approval rechecks screening. |
| `POST /review/cases/{case_id}/reject` | Same justification shape | Signed manual rejection result. |
| `POST /review/cases/{case_id}/request-resubmission` | Justification plus `group` (`id` or `biometric`) | Resubmission action; client receives only generic upload/capture action. |
| `GET /review/notifications` | `unread_only`, `since`, `limit` | Notification items contain IDs, origin and stable codes; poll every 15–30 seconds. |
| `POST /review/notifications/{notification_id}/read` | Notification UUID | `204`; receipt is for the current reviewer. |
| `POST /review/notifications/read-all` | No body | `204`; creates receipts for this reviewer’s unread notifications. |
| `GET /review/my-decisions` | `offset`, `limit` | The authenticated reviewer’s own actions and decrypted justifications. |

Every queue/detail/action is tenant-scoped. Guessed cross-bank case IDs return
404. Keep reviewer justifications out of client responses and decision
payloads.
