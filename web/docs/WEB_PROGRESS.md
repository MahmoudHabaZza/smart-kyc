# Web client progress

## Implemented

- Next.js 15 App Router, TypeScript strict configuration, Tailwind CSS, React
  Hook Form + Zod validation, TanStack Query provider and API layer, Framer
  Motion, Lucide icons, Cairo Arabic font and Arabic/English message
  dictionaries (applicant, reviewer and demo-bank namespaces).
- Same-origin API proxy rewrite (`/api/platform/*`), server-only Mock Bank route
  handlers (`/api/dev-applications`, `/api/demo-bank/*`), lightweight liveness
  route (`/api/health`), security headers, camera permission policy and
  referrer restrictions.
- One-time token extraction (`token` / `launch_token`) and URL cleanup; client
  bearer kept in `sessionStorage`; API-driven `deriveScreen` covering both
  `required_action=START_BIOMETRIC` and `current_step=biometric_start`; polling
  pause on hidden documents with terminal stop.
- Applicant screens: consent, personal info, ID camera/file fallback, image
  downscale, biometric instructions/capture, progress, retry/correction, generic
  result and return screens.
- National ID validation, bilingual error mapping (`docs/ERROR_CODES.md`),
  OpenAPI contract check (`npm run api:check`).
- Reviewer dashboard: login, role guard (`bank_reviewer` + `is_active`),
  inactivity logout, queue with URL-synced filters/search/sort/pagination and
  polling, case detail with comparison/timeline/scores/gates/risk flags, blob
  document viewer with watermark/zoom/lightbox/no download, action dialogs with
  justifications and mapped error states, notifications bell, my-decisions.
- Demo Bank stand-in (`/demo-bank`, `/return`, `/api/demo-bank/applications`,
  `/api/demo-bank/decisions/[sessionId]`), off by default and gated at server
  request time by server-side `DEMO_BANK_ENABLED=true` (or legacy
  `NEXT_PUBLIC_DEMO_BANK=true`) plus explicit runtime-only
  `DEMO_BANK_ALLOW_PRODUCTION=true` in production (one warning line when
  enabled in production). Signed decisions come only from the
  server-side mock bank pull; browser redirect query is treated as untrusted
  hints.
- Docker packaging: `web/Dockerfile` (multi-stage, `output: "standalone"`,
  non-root uid 1001, `HEALTHCHECK` on `/api/health`, build-time ARG vs runtime
  env separated) and `web/.dockerignore`.

## Verification run (this session, all gates PASS)

- `npm run lint`: PASS (exit 0, no warnings), re-verified 2027-01-01.
- `npm run typecheck`: PASS (`tsc --noEmit`, exit 0), re-verified 2027-01-01.
- `npm test`: PASS — 26 test files, 138 tests (Vitest + Testing Library,
  including applicant, reviewer and demo-bank unit/component coverage),
  re-verified 2027-01-01.
- `npm run build`: PASS — Next.js production build (`/demo-bank` and `/return`
  now server-rendered on demand as `ƒ (Dynamic)` routes so runtime env flags
  apply), re-verified 2027-01-01.
- `npm run test:e2e`: PASS — 35 Playwright tests passed (route-level mocked
  responses, Playwright's own dev server on port 3100), re-verified 2027-01-01.
- `npm run api:check`: PASS — 21 endpoint/method pairs and 77 fields,
  re-verified 2027-01-01.
- Docker (`smart-kyc-web:local`, rebuilt 2027-01-01): image size
  `438705773` bytes. Throwaway containers (`docker run` / `docker rm -f`, never
  `docker compose`) verified: without opt-in `/demo-bank`, `/return` and
  `POST /api/demo-bank/applications` all return 404; with `DEMO_BANK_ENABLED=true`
  alone (no `DEMO_BANK_ALLOW_PRODUCTION`) they still return 404; with runtime-only
  `DEMO_BANK_ENABLED=true` + `DEMO_BANK_ALLOW_PRODUCTION=true` (and
  `NEXT_PUBLIC_DEMO_BANK` empty) `/demo-bank` and `/return` return 200,
  `/api/health` returns 200, and the production warning is logged exactly once.
  All throwaway containers removed.
- Lighthouse 13.9.1 mobile (simulated throttling, production `next start` with
  `DEMO_BANK_ENABLED=true` + `DEMO_BANK_ALLOW_PRODUCTION=true` and
  `NEXT_PUBLIC_DEMO_BANK` deleted; both URLs HTTP 200, `runtimeError` none):
  - `/demo-bank`: performance 99, accessibility 100, best practices 100, SEO 100
    (FCP 776 ms, LCP 776 ms, TBT 131 ms, CLS 0.000).
  - `/return`: performance 99, accessibility 100, best practices 100, SEO 100
    (FCP 761 ms, LCP 2134 ms, TBT 44 ms, CLS 0.000).
  - Previously recorded `/client/redeem` (97/100/100/100) and `/ar/reviewer/login`
    (98/100/100/60 noindex) were not re-measured in W3d.
- Live verification against the local running backend (`localhost:8000`) and
  mock bank (`localhost:9000`): **PASS (RUN)** on 2027-01-01 with Playwright
  against `next dev` on port 3000 (no `page.route` mocks):
  - (a) `/dev/start` (`Start demo` → `/client/redeem?token=lch_****`): consent →
    personal info (synthetic `make_test_identity.py` fields + JPEGs) → ID upload
    → ID check reached `current_step=biometric_start` /
    `required_action=START_BIOMETRIC` (UI h1 `Take a selfie`, button
    `Continue to camera`) → clicked once: `POST .../biometric/start` delta = **1**
    → selfie upload → final screen **`Your request is complete`**
    (`verification_outcome=VERIFIED`, `session_status=completed`,
    `case_status=verified`); mock bank stored `outcome=verified`,
    `signature_verified=true`, `decision_source=automated`. UI `GET
    /client/session` count = 7 (UI action refetches + ~2 s processing polls;
    separate tagged verification probes excluded).
  - (b) `/demo-bank` (`Open new account` → `/client/redeem`, return URL
    `http://localhost:3000/return`): consent → personal info → ID upload → ID
    check → biometric start (`biometric_start` / `START_BIOMETRIC`) →
    `biometric/start` delta = **1** → selfie upload → final screen
    `Your request is complete` (`VERIFIED`). Clicked `Return to the bank` →
    landed on `/return?session_id=...&outcome=verified` (URL cleaned by page) →
    demo bank result screen **`Your account is ready`** with badge
    **`Signature verified`**; mock bank `outcome=verified`,
    `signature_verified=true`, `decision_source=automated`. UI `GET
    /client/session` count = 7; `/api/demo-bank/decisions/{id}` polls = 1.
  - (c) Reviewer live flow: `smoke_flow.py government_not_found --via-mock-bank`
    left a real case `PENDING_MANUAL_REVIEW` (origin `automated`) in a
    mock-bank-provisioned bank; throwaway reviewer created via backend
    `_create_reviewer` (random password kept only in a temp file, deleted after
    the test). Playwright: `/en/reviewer/login` → sign in (1 POST) → queue
    (`Cases awaiting review`, search by case ID found the case) → opened case →
    3 document images loaded as authenticated `blob:` URLs (expanded viewer
    also opened) → Approve → justification dialog (short-input hint shown and
    `Confirm` disabled for a 4-char input; 83-char justification enabled submit)
    → `Confirm` clicked once (`approve` POST count = **1**, HTTP 200,
    `status=verified`, `resolution=APPROVED`). Mock bank signed decision:
    `outcome=verified`, `signature_verified=true`, `decision_source=manual`.
    `/return?session_id=...` rendered the signed result `حسابك جاهز` with badge
    `تم التحقق من التوقيع` (Arabic default).
  - No decision reason codes appeared on any applicant screen or on `/return`
    (checked programmatically and in screenshots). Internal reason codes are
    visible only on the internal reviewer case-detail screen, by design.

## Remaining PARTIAL items (honest coverage gaps)

These exist in the implementation (with unit or partial tests) but are not
fully covered end to end by automated tests:

- Document viewer zoom: implemented (`Zoom in` / `Zoom out` buttons,
  `scale(...)`, lightbox), but NOT covered by an automated test.
- Notification toast for newly arrived items (`newNotification`): implemented
  in `notifications.tsx`, NOT covered by an automated test.
- My-decisions pagination and date filter: UI implemented (`created_from`,
  `created_to`, `offset`, `limit=50`), NOT covered by an automated test.
- Role guard Playwright path (non-reviewer / inactive profile →
  `not-authorized`): component tests exist
  (`src/components/reviewer/auth-gate.test.tsx`), no Playwright case.

Previously listed PARTIAL items now covered by automated tests (in
`src/components/reviewer/action-dialog.test.tsx` and
`e2e/reviewer-partial-closure.spec.ts`):
- 401 expiry on an action → login with `expired=1` and `returnTo` → re-login
  returns to the same case page (Playwright).
- Double-submit protection (ref lock + disabled Confirm) — one request for rapid
  double clicks/submits (component + Playwright).
- Justification bounds 10–1000 with localized hints and Confirm gating (ar + en)
  (component + Playwright).
- Network error on an action (`ApiError(0, "NETWORK_ERROR")` / `route.abort`)
  shows localized `networkError` copy and offers "Try again" retry that
  succeeds (component + Playwright).

## Constraints and operational notes

- Network upload progress is staged UI progress, not byte-accurate transport
  progress. No upload data is persisted; only the bearer token, reviewer token
  and demo bank session id survive refresh in `sessionStorage`.
- Camera capture (`getUserMedia`) requires HTTPS or `localhost`; a phone on a
  LAN IP needs an HTTPS tunnel (documented in `README.md`). Live W3d runs
  exercised real upload/verification/biometric APIs using synthetic JPEG file
  uploads; headless Chromium `getUserMedia` camera capture was not exercised.
- The initial Lighthouse run showed a console-error deduction on all measured
  pages from a missing favicon 404; adding `src/app/icon.svg` resolved it, and
  the final scores above were measured after that fix.
- `DEMO_BANK_RETURN_URL` (or mock bank `MOCK_BANK_RETURN_URL`) must be
  registered in the platform bank's `allowed_redirect_urls` pointing to `/return`
  for a live demo; see `docs/DEMO.md` and `OPEN_QUESTIONS.md`.
