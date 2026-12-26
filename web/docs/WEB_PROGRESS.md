# Web client progress

## Implemented

- Next.js App Router, TypeScript strict configuration, Tailwind CSS, React Hook
  Form + Zod validation, TanStack Query provider and API layer, Framer Motion, Lucide icons,
  Arabic font and Arabic/English message dictionaries.
- Same-origin API proxy rewrite and server-only Mock Bank route; security
  headers, camera permission policy and referrer restrictions.
- One-time token extraction and URL cleanup; client bearer kept in
  `sessionStorage`; API-driven screen derivation and polling pause on hidden
  documents with terminal stop.
- Consent, personal info, ID camera/file fallback, image downscale, biometric
  instructions/capture, progress, retry/correction, generic result and return
  screens.
- National ID validation, error mapping, OpenAPI contract check, initial unit,
  component and Playwright tests.
- Bilingual error/action copy catalog in `docs/ERROR_CODES.md`.
- Current verification run: 38 Vitest tests passed, two Playwright smoke tests
  passed, ESLint passed, TypeScript passed, OpenAPI check passed, and production
  build passed. The E2E cases cover the friendly no-token screen/language
  toggle and mocked token redemption through consent into the personal form.

## Not completed / constraints

- The documented Mock Bank application response does not include a platform
  launch URL, so `/dev/start` cannot honestly complete the requested redirect.
  See `OPEN_QUESTIONS.md`.
- E2E coverage is a smoke-level subset, not the full requested scenario matrix
  for each retry, terminal result and network failure. Camera permission and
  every screen are not yet component-tested in both locales.
- Network upload progress is staged UI progress, not byte-accurate transport
  progress. No upload data is persisted; only the bearer token and session ID
  survive refresh.
- Lighthouse measurements and live backend flow are not yet verified.
- Lighthouse mobile scores were not measured. Browser-based camera capture and
  live upload behavior were not exercised in this session.
