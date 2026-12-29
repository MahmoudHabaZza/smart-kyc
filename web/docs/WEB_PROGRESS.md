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

## W2 reviewer coverage (this pass)

Inventory (DONE / PARTIAL / MISSING) and the additions made in the last
test pass:

- Reviewer login with generic failures and lockout message: DONE
  (`web/e2e/reviewer.spec.ts`).
- Role guard for the reviewer role only: PARTIAL (`web/src/components/reviewer/auth-gate.test.tsx` added: non-reviewer and inactive profiles route to not-authorized; no Playwright for that path).
- Inactivity logout: DONE (`web/src/lib/reviewer/use-inactivity-logout.test.tsx`).
- Queue with URL-synced filters/search/sort/pagination and polling: DONE
  (`web/src/lib/reviewer/filters.test.ts`).
- Case detail with side-by-side comparison, stage timeline, score breakdown,
  gates and risk flags: DONE (`web/e2e/reviewer.spec.ts` opens the case and
  runs axe on the detail page).
- Document viewer through blob URLs (revoke on unmount, no download,
  `draggable=false`, image load error message): PARTIAL
  (`web/src/components/reviewer/document-image.test.tsx` added).
- Action dialogs: PARTIAL. Approve success is covered end to end in
  `web/e2e/reviewer.spec.ts` (test "reviewer can login, view queue, open case,
  and approve with justification"). New coverage this pass:
  `web/e2e/reviewer-actions.spec.ts` covers reject success, request
  resubmission group choice, and 409 already resolved; unit tests cover
  justification bounds and all documented error-code mappings
  (`web/src/lib/reviewer/actions.test.ts`, `web/src/lib/reviewer/errors.test.ts`).
  Still NOT covered: screening-not-clear refusal, case rejected by the
  re-check, retryable re-screen failure then success, justification too short
  or too long in the dialog, network error, 401 expiry back to login and
  return, double-submit protection.
- Notifications: PARTIAL (`web/src/components/reviewer/notifications.test.tsx`
  added: polling, unread badge, hidden-tab pause, mark read on item click,
  mark all read).
- My decisions: PARTIAL (`web/src/app/[locale]/reviewer/history/page.test.tsx`
  added: loads my decisions and shows expandable own justification; pagination
  and date filter not covered).
- Accessibility: axe on queue and case detail in `web/e2e/reviewer.spec.ts`.
- Reviewer strings only in the `reviewer` namespace: DONE
  (`web/src/lib/translations.test.ts`).
- Forbidden-word scan on every applicant screen: DONE in
  `web/e2e/applicant-scenarios.spec.ts` and others.
