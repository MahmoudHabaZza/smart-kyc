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
  `/api/demo-bank/decisions/[sessionId]`), gated by
  `NEXT_PUBLIC_DEMO_BANK=true` and refused in production builds. Signed
  decisions come only from the server-side mock bank pull; browser redirect
  query is treated as untrusted hints.
- Docker packaging: `web/Dockerfile` (multi-stage, `output: "standalone"`,
  non-root uid 1001, `HEALTHCHECK` on `/api/health`, build-time ARG vs runtime
  env separated) and `web/.dockerignore`.

## Verification run (this session, all gates PASS)

- `npm run lint`: PASS, no warnings.
- `npm run typecheck`: PASS (`tsc --noEmit`).
- `npm test`: PASS — 23 test files, 125 tests (Vitest + Testing Library,
  including applicant, reviewer and demo-bank unit/component coverage).
- `npm run build`: PASS — Next.js production build (12 static pages + dynamic
  routes, standalone output).
- `npm run test:e2e`: PASS — 31 Playwright tests on 4 workers (`npm run
  test:e2e`, default), route-level mocked responses.
- `npm run api:check`: PASS — 21 endpoint/method pairs and 77 fields.
- Docker build (`docker build -t smart-kyc-web:local web/`): PASS — image
  `438698886` bytes (disk usage 439 MB / content size 106 MB); throwaway
  container passed Docker HEALTHCHECK and `GET /api/health` returned 200
  `{"status":"ok"}`; container removed.
- Lighthouse mobile (Chrome available, final measurements): `/client/redeem`
  performance 97, accessibility 100, best practices 100, SEO 100;
  `/ar/reviewer/login` performance 98, accessibility 100, best practices 100,
  SEO 60 (internal noindex page); `/demo-bank` performance 70, accessibility
  100, best practices 100, SEO 100 and `/return` performance 48, accessibility
  100, best practices 100, SEO 100 measured on `next dev` with
  `NEXT_PUBLIC_DEMO_BANK=true` because production builds refuse demo bank routes
  by design. Demo bank dev-mode runs still flag `valid-source-maps` (dev build
  without source maps); no console errors remain on any measured page.
- Live verification against the running backend/mock bank stack: NOT RUN in
  this task (mock-bank live runs are a later phase).

## Remaining PARTIAL items (honest coverage gaps)

These exist in the implementation (with unit or partial tests) but are not
fully covered end to end by automated tests:

- Document viewer zoom: implemented (`Zoom in` / `Zoom out` buttons,
  `scale(...)`, lightbox), but NOT covered by an automated test.
- Notification toast for newly arrived items (`newNotification`): implemented
  in `notifications.tsx`, NOT covered by an automated test.
- My-decisions pagination and date filter: UI implemented (`created_from`,
  `created_to`, `offset`, `limit=50`), NOT covered by an automated test.
- Action dialog justification bounds (too short / too long disabled Confirm
  and hints) and network error (`networkError`): implemented in
  `action-dialog.tsx` / `errors.ts`, NOT covered by an automated dialog test.
- 401 expiry back to login and return (`reviewer:unauthorized` event → login
  with `expired=1` and `returnTo`): implemented, NOT covered by Playwright.
- Double-submit protection (`busy` disables Confirm while request in flight):
  implemented, NOT covered by an automated test.
- Role guard Playwright path (non-reviewer / inactive profile →
  `not-authorized`): component tests exist
  (`src/components/reviewer/auth-gate.test.tsx`), no Playwright case.

## Constraints and operational notes

- Network upload progress is staged UI progress, not byte-accurate transport
  progress. No upload data is persisted; only the bearer token, reviewer token
  and demo bank session id survive refresh in `sessionStorage`.
- Camera capture (`getUserMedia`) requires HTTPS or `localhost`; a phone on a
  LAN IP needs an HTTPS tunnel (documented in `README.md`). Browser-based camera
  capture and live upload behavior were not exercised against the real stack.
- The initial Lighthouse run showed a console-error deduction on all measured
  pages from a missing favicon 404; adding `src/app/icon.svg` resolved it, and
  the final scores above were measured after that fix.
- `DEMO_BANK_RETURN_URL` (or mock bank `MOCK_BANK_RETURN_URL`) must be
  registered in the platform bank's `allowed_redirect_urls` pointing to `/return`
  for a live demo; see `docs/DEMO.md` and `OPEN_QUESTIONS.md`.
