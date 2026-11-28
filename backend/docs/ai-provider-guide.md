# AI provider guide (Step 6)

Step 6 introduces a swappable provider layer, a single safe invocation wrapper,
deterministic mocks and a Celery pipeline framework. It deliberately contains
**no real model, no portrait extraction and no business decision logic**; later
steps register the actual ID/biometric stages.

## Provider interfaces

All interfaces live in `app/ai/interfaces.py` and accept opaque image bytes only:

| Component | Interface | Operation(s) | Result |
| --- | --- | --- | --- |
| `image_quality` | `ImageQualityAnalyzer` | `analyze_document(image)`, `analyze_selfie(image)` | `ImageQualityResult` |
| `ocr` | `OcrExtractor` | `extract(image)` | `OcrResult` |
| `forgery` | `ForgeryDetector` | `detect(image)` | `ForgeryResult` |
| `face_match` | `FaceMatcher` | `compare(id_image, selfie)`, `extract_id_portrait(id_image_bytes)` | `FaceMatchResult`, `PortraitExtractionResult` |
| `liveness` | `LivenessDetector` | `analyze(selfie)` | `LivenessResult` |

Case IDs, PII, filenames and image paths are never provider arguments. The
allowed operation names are enforced by `ProviderRegistry.method(...)`.
Step 6 initially did **not** register `extract_id_portrait`; Step 6.1 housekeeping
reversed that decision so Step 7 can store one encrypted portrait crop per ID
document version. `invoke_ai(..., operation="extract_id_portrait")` selects the
portrait result shape; every other face-match call keeps `FaceMatchResult`.

## Result contract

Every result in `app/ai/results.py` carries:

- `component`, `status` (`PASS` / `REVIEW` / `FAIL` / `ERROR`), `score` in
  `[0, 1]`, fixed non-PII `indicators`, `provider_name`, `provider_version`,
  `duration_ms` and an optional `error_code`.
- `ERROR` requires an `error_code`; non-error statuses reject one.
- Indicator keys are fixed per component (`DOCUMENT_QUALITY_KEYS`,
  `SELFIE_QUALITY_KEYS`, `FORGERY_INDICATOR_KEYS`,
  `FACE_MATCH_INDICATOR_KEYS`, `LIVENESS_ATTACK_KEYS`,
  `PORTRAIT_INDICATOR_KEYS`). PII-like or image-like keys such as `national_id`,
  `name`, `address`, `raw_text`, `image` and `portrait` are rejected by validation.
- `PortraitExtractionResult` is the one result allowed to carry a JPEG crop, in
  its dedicated `portrait_jpeg` field. The crop is never copied into
  `indicators`, stage-result telemetry, audit metadata or logs.
- `OcrResult.fields` is the only PII-shaped payload; the pipeline never logs or
  persists those values. Digit normalisation is applied by the wrapper so
  Arabic-Indic and Extended Arabic-Indic digits become ASCII before comparison.

## Safe invocation

`app/ai/invoker.py::invoke_ai(component, fn, *images, ...)` is the **single**
entry point used by stages. It:

1. validates that every input is `bytes`, `bytearray` or `memoryview`;
2. injects mock-only controls through a `ContextVar` outside the provider
   signature;
3. calls async providers directly and sync providers via `asyncio.to_thread`;
4. enforces `AI_CALL_TIMEOUT_SECONDS` (default 10s) with `asyncio.wait_for`;
5. validates the returned payload against the component result model;
6. catches every exception and returns a typed `ERROR` result — it never
   raises and never returns `PASS`.

Async providers are cancelled cooperatively on timeout. A sync provider that
overruns is discarded when its thread eventually finishes (Python cannot
force-kill a thread). Celery's soft/hard limits are only a backstop. Stable
wrapper error codes are `AI_TIMEOUT`, `AI_EXCEPTION`, `AI_INVALID_RESULT` and
`AI_INVALID_IMAGE_INPUT`.

> **Warning for real providers:** `asyncio.wait_for` cannot kill a running
> synchronous thread. A timed-out CPU-bound call keeps consuming CPU until it
> returns. Real CPU-bound providers must therefore run under Celery's hard time
> limits in isolated prefork workers, and must never hold global locks across
> inference: a hard-killed process can leave such a lock locked forever. The
> current deterministic mock provider is I/O-light and does not need this
> isolation, but a production provider must satisfy it before registration.

## Provider registry and warm-up

`ProviderRegistry` keeps one provider instance per component for the life of a
process. `warm_up_providers()` is called from the FastAPI lifespan and from
Celery's `worker_ready` signal, so startup fails early on a bad registry entry
or a refused mock provider. Unknown names are rejected by `Settings` validation
before either process starts.

Only `mock` is supported in Step 6:

```text
AI_PROVIDER_IMAGE_QUALITY=mock
AI_PROVIDER_OCR=mock
AI_PROVIDER_FORGERY=mock
AI_PROVIDER_FACE_MATCH=mock
AI_PROVIDER_LIVENESS=mock
```

Any other value fails startup with the list of supported providers. Real SDKs
can be added later by extending the registry; no caller or result contract
changes.

## Deterministic mocks and scenarios

`MockAiProvider` implements all five interfaces with fixed telemetry
(`provider_name=mock`, `provider_version=1.0.0`). Scenario selection is a
mock-only side-channel in `app/ai/context.py::MockContext`; it is never passed
to a provider function. When the pipeline invokes OCR, it puts the entered case
fields into that side-channel so the happy mock OCR echoes the entered data
without exposing those values in any provider signature or persisted result.

Available scenarios:

| Scenario | Effect |
| --- | --- |
| `happy` | clean pass for every component (default) |
| `low_quality` | document/selfie quality `REVIEW` |
| `ocr_missing_fields` | empty DOB/address and `REVIEW` |
| `ocr_low_confidence` | low field confidence and `REVIEW` |
| `ocr_mismatch` | deliberately mismatched extracted values, `PASS` verdict |
| `forgery_suspicious` | high tampering risk and `FAIL` |
| `liveness_borderline` | `REVIEW` |
| `liveness_suspicious` | `FAIL` |
| `selfie_no_face` | selfie quality `FAIL` on `face_presence` |
| `selfie_face_not_visible` | selfie quality `FAIL` on `face_visibility` |
| `selfie_low_resolution` | selfie quality `FAIL` on `resolution` |
| `selfie_poor_lighting` | selfie quality `FAIL` on `lighting` |
| `selfie_blurry` | selfie quality `FAIL` on `blur` |
| `selfie_face_not_centered` | selfie quality `FAIL` on `face_position` |
| `selfie_quality_borderline` | selfie quality `REVIEW`, all indicators `0.72` |
| `face_ambiguous` | `REVIEW` |
| `face_low` | `FAIL` |
| `no_face_found` | `FAIL`, both faces undetected / no portrait crop |
| `portrait_multiple_faces` | two detected faces, no crop, `REVIEW` |
| `portrait_low_confidence` | one weak detection, no crop, `REVIEW` |
| `timeout` | sleep past the invocation timeout → `AI_TIMEOUT` |
| `exception` | raise → `AI_EXCEPTION` |
| `error` | return a component-shaped `ERROR` with `MOCK_ERROR` |

The default is `AI_DEFAULT_MOCK_SCENARIO=happy`. An unknown default fails
startup.

### Per-case scenario CLI (development only)

The dev-only table `ai_scenario_overrides` stores just `bank_id`, `case_id`,
`component`, `scenario` and timestamps. An exact component override wins over
the `all` override. It contains no PII, image data or business values and is
tenant-scoped like the case it controls.

```bash
python -m app.ai.cli set-scenario --case-id <uuid> --scenario happy
python -m app.ai.cli set-scenario --case-id <uuid> --component ocr \
  --scenario ocr_mismatch
python -m app.ai.cli list-scenario --case-id <uuid> --component all
python -m app.ai.cli clear-scenario --case-id <uuid> --component ocr
```

Writes (and reads through this CLI) are refused outside `ENVIRONMENT=development`
unless `ALLOW_MOCK_AI_IN_PROD=true` is explicitly set for a demo. Mock providers
themselves are subject to the same gate.

## Pipeline and queues

`app/workers/pipeline.py` defines `Stage`, `StageOutcome`, `StageContext` and
`PipelineRunner`. A run:

- loads the case with `case_tenant_scope`; a missing case or wrong tenant fails
  loudly;
- guards each stage with an expected entry status, making duplicate deliveries
  idempotent (`ai.pipeline.noop` is audited);
- records `ai.stage.started` and `ai.stage.completed` / `ai.stage.failed` audit
  events with identifiers and reason codes only;
- persists `stage_results` telemetry (`provider_name`, `provider_version`,
  `duration_ms`, `error_code`, bounded indicators) and increments retry counters
  under a row-locked transition;
- converts a stage crash or bad result shape to an `ERROR` stage result and
  moves the case to `PENDING_MANUAL_REVIEW` with reason
  `AI_PROCESSING_FAILURE`;
- raises `InfrastructureError` only for DB/Redis/storage-type failures so the
  Celery task can retry with manual backoff (1s then 2s, max 2) and fail safe
  after the final retry.

`ID_VERIFICATION_STAGES` is intentionally empty in Step 6. The framework is
registered, tested and wired; adding real ID/biometric stages is Step 7+ work.

A valid ID upload calls `enqueue_id_verification(case_id)`. It moves the case
to `id_verification_in_progress` inside the upload transaction and registers an
after-commit callback. The callback sends only `bank_id` and `case_id` as
strings to `app.workers.tasks.run_id_verification` on the dedicated `ai`
queue. The bank is reloaded from the case row by the task. Broker failures are
logged and swallowed so a committed upload does not become a false 500.

Run the dedicated worker separately:

```bash
celery -A app.workers.celery:celery_app worker --loglevel=INFO \
  --queues=ai --concurrency=${AI_WORKER_CONCURRENCY:-2}
```

The existing `worker` service consumes `default` (maintenance/beat tasks). The
Celery route sends `run_id_verification` to `ai`; `acks_late` and
`reject_on_worker_lost` prevent a crashed AI job from being silently dropped.

## External verification services (Step 9)

Step 9 adds a second, separate provider boundary for I/O-backed checks. It is not an AI provider: `GOV_PROVIDER=mock` and `BLACKLIST_PROVIDER=mock` are the only supported values, and no real registry, sanctions list, network SDK or bank callback is contacted. These checks are backend-triggered only. There is no Step 10 decision engine, decision signing, bank callback or manual-review API in this repository.

### Settings and startup

| Setting | Default | Purpose |
| --- | --- | --- |
| `GOV_PROVIDER` | `mock` | Government registry provider name |
| `BLACKLIST_PROVIDER` | `mock` | Blacklist screening provider name |
| `EXTERNAL_CALL_TIMEOUT_SECONDS` | `5.0` | Per-call `asyncio.wait_for` bound |
| `EXTERNAL_SERVICE_MAX_RETRIES` | `2` | Extra in-task attempts after the first call |
| `EXTERNAL_RETRY_BACKOFF_SECONDS` | `1.0` | Base delay; retry `i` sleeps `1.0 * 2**i` seconds |

`Settings` validates both provider names against the single supported value `mock` at import time, so an unknown name fails startup with the supported list. `warm_up_external_providers()` exists in `app/external/registry.py` but is not currently called from the FastAPI lifespan or the Celery `worker_ready` signal; the process-wide `get_external_registry()` loads each provider lazily on the first `method(...)` call. The registry also rechecks the provider name, which guards tests that mutate the cached `Settings` object. Mock providers and scenario writes are refused outside `ENVIRONMENT=development` unless `ALLOW_MOCK_AI_IN_PROD=true` is set explicitly for a demo.

### Safe invocation and result models

`app/external/invoker.py::invoke_external` is the single call path. Provider methods take **no arguments**: the wrapper rejects any signature with a required parameter. The selected scenario, wrapper-only case fields (`national_id`, `full_name`, `date_of_birth`, `gender`) and the per-task DB session live in an `ExternalMockContext` `ContextVar` that is set around the call and reset in `finally`; none is a provider argument or a persisted provider payload.

Every result is revalidated with strict, frozen Pydantic models (`extra="forbid"`): `GovernmentResult`, `BlacklistResult` and `AutomatedCheckResult`. `FOUND` government results require `registered_full_name`, `date_of_birth` and `gender`; `NOT_FOUND` must not carry them; `ERROR` requires an `error_kind`. Blacklist `MATCH` requires at least one `BlacklistMatch` descriptor, non-`MATCH` forbids descriptors, and `ERROR` requires an `error_kind`; a descriptor contains only `list_type` and `match_type`. Contradictory or unexpected payloads become typed `EXTERNAL_INVALID_RESPONSE` ERROR results, other exceptions become `EXTERNAL_ERROR`, and timeouts become `EXTERNAL_TIMEOUT`. Logs carry only service, provider, error code/kind, exception type and case ID.

### In-task retries

Only temporary service errors and timeouts are retried inside the Celery task; `EXTERNAL_INVALID_RESPONSE` and permanent registry errors are not. The first attempt plus at most `EXTERNAL_SERVICE_MAX_RETRIES` extra attempts are bounded by `EXTERNAL_CALL_TIMEOUT_SECONDS` each, with `EXTERNAL_RETRY_BACKOFF_SECONDS * 2**retry_index` delays. Each retry emits the `external_call_retried` audit action with stage, service, attempt numbers and error code. These availability retries never consume `RetryStage` counters; client retries remain separate.

### Per-bank gates and routing

`scoring_configs.external_thresholds` is tenant-scoped, seeded by `create_bank` and migration `f7c2a9d4b6e1`. It has exactly two keys: `gov_name_similarity_min=0.80` and `blacklist_name_only_action=reject` (or `manual_review`). Unknown keys, non-numeric/out-of-range similarity or any other action raise `EXTERNAL_THRESHOLDS_INVALID` (HTTP 500) before stage writes; there is no silent fallback.

`AUTOMATED_VERIFICATION_STAGES` runs in this fixed order and stops at the first non-`PASSED` outcome:

1. `completeness_check`
2. `blacklist_screening`
3. `government_check`
4. `automated_checks_result`

Blacklist screening deliberately precedes the government lookup so a known bad actor is rejected without querying the fake registry (a deviation from Activity Diagram 4). These are `StageType` values; historical labels such as `data_match`, `forgery`, `ocr_extraction`, `data_comparison`, `forgery_detection`, `portrait_extraction`, `id_result`, `government` and `blacklist` remain for older stage rows and are never renamed.

| Outcome | Case result and internal reason code |
| --- | --- |
| Missing personal field, OCR data, active ID portrait or passed ID/biometric stage | `pending_manual_review` / `INCOMPLETE_VERIFICATION`; a system-integrity gap, not `resubmission_required` |
| Blacklist `ID_EXACT` | `rejected` / `BLACKLIST_MATCH`; government check is skipped |
| Blacklist `NAME_ONLY` | `rejected` / `BLACKLIST_MATCH` by default; `pending_manual_review` / `BLACKLIST_NAME_ONLY_REVIEW` with the bank override |
| Blacklist error/timeout | `pending_manual_review` / `BLACKLIST_UNAVAILABLE` |
| Registry temporary error/timeout | `pending_manual_review` / `GOV_UNAVAILABLE` |
| Registry permanent error or invalid payload | `pending_manual_review` / `GOV_VERIFICATION_FAILED` |
| Registry `NOT_FOUND` | `pending_manual_review` / `GOV_RECORD_NOT_FOUND` |
| Name/DOB/gender mismatch | `pending_manual_review` / `GOV_IDENTITY_MISMATCH` |
| All four stages clean | `automated_checks_passed`; `enqueue_decision` only logs |

Name similarity is a non-PII `name_similarity` telemetry ratio computed from normalized names; only field names (`full_name`, `date_of_birth`, `gender`) are stored on a mismatch, never field values. Terminal automated outcomes carry unsigned `Decision` rows with `DecisionSource.AUTOMATED`. A future reviewer must not approve unless `blacklist_status == clear`; that is a forward constraint for Step 12, not a current endpoint.

### Deterministic mocks and dev scenarios

Mock clients read only the platform-managed `mock_gov_records` and `mock_blacklist_entries` tables under `platform_scope()`. No address or blacklist `notes` value is copied into results, stage telemetry, audit metadata, decisions or client responses. Per-case overrides live in the tenant-scoped `external_scenario_overrides` table (IDs and labels only). An exact service override wins over the `all` shortcut; with no override the defaults are government `match` and blacklist `clear`. Scenario writes/clears reuse the AI demo gate: development only unless `ALLOW_MOCK_AI_IN_PROD=true`.

| Government scenario | Effect |
| --- | --- |
| `match` | Found record matching the entered identity (default) |
| `mismatch_name` | Found record with a different registered name |
| `mismatch_dob` | Found record with a different date of birth |
| `mismatch_gender` | Found record with the opposite gender |
| `not_found` | Fake registry has no record |
| `temporary_error` | Retryable service error |
| `permanent_error` | Non-retryable service error |
| `invalid_response` | Contradictory payload; `EXTERNAL_INVALID_RESPONSE`, not retried |
| `timeout` | Retryable invocation timeout |

| Blacklist scenario | Effect |
| --- | --- |
| `clear` | No match (default) |
| `id_match` | `ID_EXACT` match; rejects |
| `name_match` | `NAME_ONLY` match; follows the bank action |
| `error` | Retryable service error |
| `invalid_response` | Malformed match descriptor; `EXTERNAL_INVALID_RESPONSE`, not retried |
| `timeout` | Retryable invocation timeout |

```bash
python -m app.external.cli set-scenario --case-id <uuid> --service government --scenario match
python -m app.external.cli set-scenario --case-id <uuid> --service blacklist --scenario id_match
python -m app.external.cli list-scenario --case-id <uuid>
python -m app.external.cli clear-scenario --case-id <uuid> --service blacklist
```

`--service` accepts `government`, `blacklist` and `all`; `all` accepts labels from either list. Unknown service or scenario labels return `EXTERNAL_SCENARIO_INVALID` (HTTP 422).

### Queues, watchdog and client payload

A clean biometric result moves the case to `automated_verification_in_progress`; the after-commit hook publishes `run_automated_verification` to the `default` queue with only `bank_id` and `case_id` as strings. Celery routes `app.workers.tasks.run_automated_verification` to `default`, and the lost-dispatch watchdog also redispatches `AUTOMATED_VERIFICATION_IN_PROGRESS` cases. The final `enqueue_decision` hook remains log-only.

`GET /client/session` exposes only `automated_current_stage` (a `StageType` value) and a generic `verification_outcome` (`NONE`, `VERIFICATION_REJECTED`, `PENDING_REVIEW`). It never returns `BLACKLIST_*` or `GOV_*` codes, internal `BlacklistStatus`/`GovernmentStatus` values, case statuses, list/match types, similarity scores, names, addresses or national IDs. Stage results, audit metadata, decisions and logs likewise carry identifiers, stage names, stable codes, counts, field/list/match-type labels and the non-PII `name_similarity` ratio only.

### Audit actions and error codes

Step 9 audit actions: `automated_verification_started`, `completeness_passed`, `completeness_incomplete`, `blacklist_screened_clear`, `blacklist_match`, `blacklist_unavailable`, `government_check_passed`, `government_identity_mismatch`, `government_record_not_found`, `government_unavailable`, `government_verification_failed`, `external_call_retried`, `automated_checks_passed`, `automated_verification_manual_review` and `automated_verification_rejected`. Generic `ai.stage.*`, `ai.pipeline.noop` and watchdog actions are reused; metadata contains no personal data.

Step 9 stable codes are `INCOMPLETE_VERIFICATION`, `BLACKLIST_MATCH`, `BLACKLIST_NAME_ONLY_REVIEW`, `BLACKLIST_UNAVAILABLE`, `GOV_IDENTITY_MISMATCH`, `GOV_RECORD_NOT_FOUND`, `GOV_UNAVAILABLE`, `GOV_VERIFICATION_FAILED`, `EXTERNAL_THRESHOLDS_INVALID`, `EXTERNAL_ERROR`, `EXTERNAL_TIMEOUT`, `EXTERNAL_INVALID_RESPONSE` and `EXTERNAL_SCENARIO_INVALID`. Wrapper failures use `EXTERNAL_ERROR`, `EXTERNAL_TIMEOUT` or `EXTERNAL_INVALID_RESPONSE`; bad CLI labels use `EXTERNAL_SCENARIO_INVALID`; bad bank configuration uses `EXTERNAL_THRESHOLDS_INVALID`. These codes are internal and never become client messages.
