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
