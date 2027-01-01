# Applicant screens

The `deriveScreen` function (`src/lib/flow/derive-screen.ts`) is the only route
from a `SessionStatusResponse` to an applicant screen. `Screen` values are:
`consent`, `personal`, `id`, `processing`, `biometricStart`, `selfie`,
`correction`, `idRetry`, `selfieRetry`, `verified`, `rejected`, `review`,
`cancelled`, `expired`, `unknown`. Unknown enum/step/action values show the safe
wait/help screen (`unknown`). Terminal screens stop polling.

All applicant strings live in `messages/ar.json` and `messages/en.json` (never
in `messages/reviewer/*` or `messages/demo-bank/*`). The consent notice itself
is fetched from `/api/platform/client/consent-notice` in the selected language.
Error codes are mapped centrally in `src/lib/errors.ts` and catalogued in
[`ERROR_CODES.md`](./ERROR_CODES.md); internal failure arrays, scores, gates
and reviewer vocabulary are never rendered. Every e2e scenario in
`e2e/applicant-scenarios.spec.ts` runs a forbidden-word scan on the screen.

| Condition (evaluated in priority order) | `Screen` | Rendered view | Main message keys |
| --- | --- | --- | --- |
| `session_status === "expired"` or `current_step === "expired"` or expired session error | `expired` | Session expired screen with return-to-bank action | `expiredTitle`, `expiredBody`, `returnBank` |
| `session_status === "cancelled_consent_declined"` or `current_step === "cancelled"` or `case_status === "CANCELLED"` | `cancelled` | Request ended (generic, no reason codes) | `cancelledTitle`, `cancelledBody`, `returnBank` |
| `case_status === "VERIFIED"` or `verification_outcome === "VERIFIED"` | `verified` | Completion screen with return-to-bank action (if return URL is safe) | `verifiedTitle`, `verifiedBody`, `returnBank` |
| `case_status === "REJECTED"` or `verification_outcome` terminal rejected (`case_status`/`verification_outcome` mapping) | `rejected` | Generic could-not-complete screen, no internal reasons | `rejectedTitle`, `rejectedBody`, `returnBank` |
| `case_status === "PENDING_MANUAL_REVIEW"` or `current_step === "pending_manual_review"` | `review` | Pending manual review (safe to leave page; polling stops/backs off per flow) | `reviewTitle`, `reviewBody`, `returnBank` |
| `required_action === "CORRECT_PERSONAL_DATA"` | `correction` | Personal details form showing only mismatched field names returned by session | `correctionTitle`, `field_*` (for `id_mismatched_fields` entries only) |
| `required_action === "UPLOAD_NEW_ID_IMAGE"` | `idRetry` | ID camera / file upload retry with attempts info where applicable | `idRetryTitle`, `idBody`, `cameraStart`, `chooseFile`, `attempts` |
| `required_action === "CAPTURE_NEW_SELFIE"` | `selfieRetry` | Selfie retry screen, generic guidance and remaining attempts | `selfieRetryTitle`, `selfieBody`, `attempts`, `startSelfie` |
| `current_step === "biometric_start"` OR `required_action === "START_BIOMETRIC"` | `biometricStart` | Biometric intro instructions (`BiometricIntro`) and start button calling idempotent `POST /client/biometric/start` once | `inst_face`, `inst_straight`, `inst_light`, `inst_cover` (mapped from instruction codes), `startSelfie` |
| `required_action === "WAIT"` or `current_step` in `id_verification_in_progress`, `biometric_verification_in_progress`, `verification_in_progress` | `processing` | Progress screen (step list and live region), keeps polling | `processingTitle`, `processingBody`, `stepId`, `stepFace`, `stepFinal` |
| `current_step === "consent"` (active non-terminal session) | `consent` | Privacy notice, version, accept and decline buttons (decline ends with `cancelled` copy) | `consentTitle`, `welcome`, `version`, `accept`, `decline`, `noticeLoading` |
| `current_step === "personal_info"` | `personal` | Personal details form (React Hook Form + Zod; national ID check digit/format validation; min age check) | `personalTitle`, `personalBody`, `fullName`, `dob`, `address`, `nationalId`, `gender`, `male`, `female`, `continue` |
| `current_step === "id_verification"` | `id` | ID camera viewfinder (`getUserMedia`) or file picker fallback; downscale + JPEG upload; upload progress indicator; offline/banner support | `idTitle`, `idBody`, `cameraStart`, `capture`, `retake`, `usePhoto`, `chooseFile`, `upload`, `cameraFallback` |
| `current_step === "selfie_capture"` | `selfie` | Selfie instructions then camera / file capture and upload | `selfieTitle`, `selfieBody`, `startSelfie`, `cameraStart`, `capture`, `usePhoto`, `chooseFile`, `upload` |
| Any other/unknown combination of `session_status`, `case_status`, `current_step`, `required_action` | `unknown` | Safe wait/help message; user can retry or contact bank | `unknownTitle`, `contactBank` |

## Cross-cutting overlays and states on `/client/redeem`

- Language toggle in top bar (`language`): switches `ar`/`en`, sets `dir` to
  `rtl`/`ltr` and persists `locale` in `sessionStorage`.
- Offline banner (`offlineBanner`) and API error banner with `retry` when
  `useSession` reports a non-terminal fetch error; rate-limit copy `rate` with
  seconds; generic fallback `generic`.
- One-time launch token (`?token=` or `?launch_token=`) is redeemed once and
  removed from the URL; client bearer is held in `sessionStorage`
  (`client-token`) and not logged. No-launch and already-redeemed sessions show
  safe friendly copy (`notFound` / mapped error key).

## Non-applicant routes

- `/dev/start` and `/api/dev-applications`: local development launcher (gated by
  `NEXT_PUBLIC_DEV_TOOLS=true` and non-production).
- `/demo-bank` and `/return` (plus `/api/demo-bank/*`): Demo Bank stand-in (gated
  at server request time by `DEMO_BANK_ENABLED=true` or legacy
  `NEXT_PUBLIC_DEMO_BANK=true`, plus `DEMO_BANK_ALLOW_PRODUCTION=true` in
  production). Strings are isolated in
  `messages/demo-bank/{en,ar}.json`. See [`DEMO.md`](./DEMO.md).
- `/{ar|en}/reviewer/...`: bank reviewer dashboard (strings isolated in
  `messages/reviewer/{en,ar}.json`). See [`REVIEWER.md`](./REVIEWER.md).
- `/api/health`: lightweight liveness JSON `{"status":"ok"}` (no upstream calls).
