# Demo Bank presenter guide and reference

The Demo Bank is a web stand-in for a bank's mobile app (mobile phone frame,
Arabic default with English toggle). It is **off by default**.

Enablement is decided server-side (so one image works for both modes):
- set `DEMO_BANK_ENABLED=true` (server-side runtime flag read on every request —
  the recommended way to toggle demo bank in a prebuilt image) or
  `NEXT_PUBLIC_DEMO_BANK=true` (legacy/compat flag; `NEXT_PUBLIC_*` vars are
  inlined at build time, though dev servers also read them at request time);
- in production (`NODE_ENV=production`) you must also set the explicit
  server-side opt-in `DEMO_BANK_ALLOW_PRODUCTION=true` (always read at runtime).

When disabled, `/demo-bank` and `/return` return a generic not-found response
and both `/api/demo-bank/*` route handlers return HTTP 404. When enabled in
production mode the server logs one warning line at startup
(`[demo-bank] enabled in production mode (DEMO_BANK_ALLOW_PRODUCTION=true)`).

## Routes

| Route | Kind | Purpose |
| --- | --- | --- |
| `/demo-bank` | Page (`src/app/demo-bank/page.tsx`) | Bank mobile home: `Open new account` (`فتح حساب جديد`) button, plus a resume card when a session id is saved in `sessionStorage`. Not under `[locale]`; language comes from the client `LocaleProvider` (`sessionStorage.locale`, default `ar`). |
| `/return` | Page (`src/app/return/page.tsx`) | Return URL path the mock bank registers (path component `/return`, outside `[locale]`). Treats query `session_id` and `outcome` as **untrusted hints**, saves the validated `session_id` in `sessionStorage` (`demoBank.sessionId`), and strips the query string with `history.replaceState` to `/return`. Falls back to the `sessionStorage` session id if the query has no valid id. |
| `/api/demo-bank/applications` (`POST`) | Server route handler (`src/app/api/demo-bank/applications/route.ts`) | Calls mock bank `POST {MOCK_BANK_URL}/applications` with a fresh `client_reference` and `failures_remaining: 0`. Returns only `{ verification_url, session_id }` after validating `verification_url` is an `http(s)` URL and `session_id` matches a safe id pattern. Never forwards bank API keys, never logs the launch URL/token. |
| `/api/demo-bank/decisions/[sessionId]` (`GET`) | Server route handler (`src/app/api/demo-bank/decisions/[sessionId]/route.ts`) | Calls mock bank `GET {MOCK_BANK_URL}/decisions/{session_id}` server-side. Strips `reason_codes`, `payload`, `summary`, `signature`, `kid`, `canonical_json`, delivery ids and reference fields. Returns only `{ state: "final", outcome: "verified"\|"rejected"\|"cancelled", signatureVerified: boolean }` (from signed payload `outcome` and mock bank `signature_verified === true`), `{ state: "pending" }` (HTTP 404 when the mock bank has no accepted signed webhook yet), `{ state: "unknown" }`, or `{ state: "unavailable" }`. Invalid ids return HTTP 400 without calling upstream. |

## Environment variables

| Variable | Scope | Default | Notes |
| --- | --- | --- | --- |
| `DEMO_BANK_ENABLED` | Server only (runtime, request-time) | `false` / unset (off) | Preferred enable flag. One Docker image can serve both modes because this is read at request time. |
| `NEXT_PUBLIC_DEMO_BANK` | Client + server (also accepted at runtime) | `false` / unset (off) | Legacy/compat flag; also accepted by the server gate. Playwright's dev web server defaults it to `"true"` via `playwright.config.ts`. |
| `DEMO_BANK_ALLOW_PRODUCTION` | Server only (runtime, request-time) | `false` / unset (off) | Required **in addition** when `NODE_ENV=production`. Explicit opt-in so production stays off by default. |
| `MOCK_BANK_URL` | Server only (never `NEXT_PUBLIC_*`) | unset (route handlers return 503 `unavailable` when missing) | Base URL of the mock bank service (for local dev `http://127.0.0.1:9000` or `http://localhost:9000`). |
| `DEMO_BANK_RETURN_URL` | Server only, optional | unset (do not send `return_url`) | Optional per-request `return_url` override sent by `POST /api/demo-bank/applications`. Only set this on the server; never accept it from browser input. |

## The return URL and how to point it at this app

What the backend actually registers (read from `backend/mock_bank/README.md`,
`backend/mock_bank/app.py`, and `backend/app/modules/client/router.py`):

1. `POST /applications` on the mock bank accepts an optional `return_url`; if
   omitted it uses `MOCK_BANK_RETURN_URL` from the mock bank server environment,
   which defaults to `https://bank.example.test/return`.
2. That `return_url` must be an exact entry in the platform bank's
   `allowed_redirect_urls` (otherwise platform session creation returns 400
   `REDIRECT_URL_NOT_ALLOWED` and our route handler returns a generic 502).
3. When the applicant finishes (or cancels/expires) on the client app and the
   client calls `/client/session/redirect`, the platform builds a 303 redirect
   to that registered `return_url` with query parameters
   `session_id=<uuid>` and
   `outcome=verified|rejected|pending_review|cancelled`.

Because `/return` on `https://bank.example.test` is an external placeholder host,
for a local browser demo the operator must point the return URL at the host
serving this Next.js app, using **one** of these two options:

- **Option A (mock bank setting):** configure the mock bank's
  `MOCK_BANK_RETURN_URL` (and `MOCK_BANK_CLIENT_WEB_URL` if needed) and register
  the exact same URL in the bank's `allowed_redirect_urls` — e.g.
  `http://localhost:3000/return` — then leave `DEMO_BANK_RETURN_URL` unset in
  `web/.env.local`.
- **Option B (web server override):** set `DEMO_BANK_RETURN_URL` in
  `web/.env.local` to an exact URL already registered in the bank's
  `allowed_redirect_urls` (e.g. `DEMO_BANK_RETURN_URL=http://localhost:3000/return`).

Neither option requires Docker changes from this app; changing mock bank or bank
allow-list configuration is done by the backend/operator side. **Live verification
of the real redirect back to `http://localhost:3000/return` has not been run in
this task** (mock bank / backend live runs are a later phase).

## How each outcome is displayed

All decisions come from polling `GET /api/demo-bank/decisions/{sessionId}` with
backoff **2 s → 4 s → 8 s** (capped at 8 s), stopping on a final outcome and
pausing timers while the tab is hidden (`document.visibilityState !== "visible"`),
resuming immediately when visible again. Query `outcome` only chooses between the
two non-final pending headings; it **never** produces a verified/rejected/cancelled
result on its own.

- **verified** (`payload.outcome === "verified"`): heading `Your account is ready`
  / `حسابك جاهز`. The `Signature verified` / `تم التحقق من التوقيع` badge is shown
  **only** when the mock bank reports `signature_verified: true`.
- **rejected** (`payload.outcome === "rejected"`): generic message only
  (`We could not approve your application` / `تعذّر قبول طلبك`). Reason codes are
  stripped by the server route handler and never rendered or logged, even though
  the signed platform payload contains them.
- **pending review / pending** (no signed webhook delivered yet — mock bank 404):
  if the untrusted redirect hint was `outcome=pending_review` (or a resumed hint
  stored in `sessionStorage`), shows `Your application is being reviewed` /
  `طلبك قيد المراجعة` explaining that a bank specialist will review it; otherwise
  shows a generic not-available-yet message. Keeps polling, offers
  `Try again now` and `Come back later` (navigates to `/demo-bank`, where the
  resume card from `sessionStorage` offers `View application status` back to
  `/return`). When a reviewer later approves/rejects the case, the platform's
  signed decision reaches the mock bank webhook and the polling loop shows the
  final verified or rejected outcome.
- **cancelled** (`payload.outcome === "cancelled"`, e.g. consent declined):
  shows `Your request was cancelled` / `تم إلغاء طلبك`.
- **unknown / not-yet-available or upstream error**: unknown payload shape or
  upstream 5xx/network failure renders a safe generic state with retry and
  continue-polling; upstream error text is never forwarded.

## What is mocked and what is not

- **Real services (in a live demo):** the mock bank FastAPI service, platform
  session creation, the applicant verification flow at `/client/redeem`, the
  reviewer dashboard at `/ar/reviewer`, and Ed25519 signing + mock bank signature
  verification on the webhook.
- **Mocked stand-in:** the Demo Bank web pages themselves are a stand-in for the
  bank's own mobile app frontend. In this task's automated tests, browser API
  calls are mocked with Playwright `page.route` and unit tests mock `fetch`.

## Presenter walkthrough (live setup)

> Live end-to-end walkthrough against the real stack is **not yet verified** in
> this task. Automated e2e coverage below uses mocked routes.

1. Start the backend stack and mock bank with a return URL registered in the bank
   allow-list pointing at this app's origin `/return` (see options above).
2. Set `MOCK_BANK_URL=http://localhost:9000`, `PLATFORM_API_URL=http://localhost:8000`,
   `DEMO_BANK_ENABLED=true` (or `NEXT_PUBLIC_DEMO_BANK=true`) in `web/.env.local`,
   then run `npm run dev`. For a production-mode image, also set
   `DEMO_BANK_ALLOW_PRODUCTION=true` at container runtime.
3. Open `http://localhost:3000/demo-bank` and click **Open new account**
   (or switch to English first with the language button).
4. Complete the applicant flow; to show **verified**, finish automated checks;
   to show **pending review → reviewer approval**, leave the case in review and
   click **Come back later**, approve it in the reviewer dashboard, then return to
   `/demo-bank` → **View application status** (or leave the tab open) to see the
   final signed outcome with the signature badge; to show **rejected** (generic)
   or **cancelled**, decline consent (cancelled) or trigger a terminal rejection
   (rejected generic message only).

## Verification evidence (this task, automated only)

Run and passed in this task:

- Unit tests for both route handlers with mocked `fetch` (15 tests): success,
  upstream 404 not-yet-available, upstream 5xx, network failure, missing
  `MOCK_BANK_URL`, invalid session id, non-http(s) `verification_url`, flag off,
  and `NODE_ENV=production` refusal. Verified no `reason_codes` or bank key are
  forwarded.
- Component tests in `ar` and `en` for verified (with and without signature
  badge), rejected (with reason codes injected into mocked API response to prove
  they are not displayed), pending review, pending, cancelled, unknown,
  unavailable, flag-off, production refusal, language toggle, home launch
  redirect and `sessionStorage` handling, and untrusted return query handling.
- Unit tests for 2s/4s/8s polling backoff, stop on final, pause in hidden tabs,
  and `sessionStorage` persistence/validation.
- Playwright e2e (`web/e2e/demo-bank.spec.ts`, 7 tests, mocked browser routes):
  four outcomes including pending review → come back later → resume from
  `sessionStorage` → verified, signature badge gating, untrusted `outcome` query
  overridden by signed decision, ar/en switching and `dir` attribute, and
  unknown/unavailable safe states.
- Forbidden-word scan on every rendered demo-bank screen in unit, component and
  Playwright tests: uses the existing applicant forbidden-phrase list
  (`applicantForbidden` in `src/lib/forbidden-phrases.ts`) **plus** `reason(s)` /
  `reason_code`, Arabic `سبب` / `سباب`, and raw `SCREAMING_SNAKE_CASE` reason code
  tokens, and checks no `BLACKLIST` string appears.

## Verified results (2027-01-01, W3d)

- Unit/component + build + e2e gates all run on the final code: `npm run lint`
  PASS, `npm run typecheck` PASS, `npm test` PASS (26 files, 138 tests),
  `npm run build` PASS (`/demo-bank` and `/return` dynamic `ƒ` routes),
  `npm run test:e2e` PASS (35 Playwright tests), `npm run api:check` PASS.
- Docker (`smart-kyc-web:local`) runtime opt-in verified with throwaway
  containers: default env and `DEMO_BANK_ENABLED=true` alone both return 404 on
  `/demo-bank` and `/return`; `DEMO_BANK_ENABLED=true` +
  `DEMO_BANK_ALLOW_PRODUCTION=true` with `NEXT_PUBLIC_DEMO_BANK` empty returns
  200 on both pages and 200 on `/api/health`, logging the production warning
  exactly once. Containers removed afterwards.
- Production-mode Lighthouse 13.9.1 (mobile, simulated throttling) against
  `next start` with `DEMO_BANK_ENABLED=true`, `DEMO_BANK_ALLOW_PRODUCTION=true`
  and `NEXT_PUBLIC_DEMO_BANK` deleted: both `/demo-bank` and `/return` scored
  **performance 99, accessibility 100, best practices 100, SEO 100** (HTTP 200,
  no runtime error). Note: `next start` prints Next.js's standard informational
  warning about `output: standalone` in `package.json` config, but serves all
  routes normally; the Docker image itself runs `node server.js` (standalone).
- Live demo-bank flow (Playwright on `next dev` port 3000, zero route mocks,
  real backend `:8000` and mock bank `:9000`): `/demo-bank` → consent → personal
  info → ID JPEG → `biometric_start` / `START_BIOMETRIC` → one
  `biometric/start` POST → selfie JPEG → `Your request is complete` →
  `Return to the bank` → `/return` rendered **`Your account is ready`** with
  **`Signature verified`** badge backed by the mock bank's signed `verified`
  decision (`decision_source=automated`). A separate live reviewer run
  (`government_not_found` smoke case, throwaway reviewer) approved a case in
  review and produced a signed `verified` decision with `decision_source=manual`
  which `/return` also displayed as verified with the signature badge.
