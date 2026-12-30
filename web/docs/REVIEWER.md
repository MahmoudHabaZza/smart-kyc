# Reviewer dashboard

Internal manual review UI for bank reviewers. All reviewer strings live only in
`messages/reviewer/en.json` and `messages/reviewer/ar.json` and are accessed via
`rt()` from `LocaleProvider`; applicant messages never contain reviewer
vocabulary (`src/lib/translations.test.ts`). The reviewer layout sets
`robots: noindex` metadata.

## Routes

- `/reviewer` → redirects to `/ar/reviewer`.
- `/{locale}/reviewer/login` (`locale` = `ar` or `en`): email/password login via
  `/api/platform/auth/login`. Shows safe generic failure copy (`loginFailed`),
  lockout/rate-limit copy (`rateLimited`, HTTP 429) and `sessionExpired` when
  arriving with `?expired=1` or after expiry. After login it calls `/auth/me`
  to load the profile:
  - `role === "bank_reviewer"` and `is_active === true` → redirect to `returnTo`
    (only local `/<locale>/reviewer/...` paths) or `/{locale}/reviewer`.
  - Other roles (e.g. `admin`, `auditor`) or `is_active === false` → clear
    session and redirect to `/{locale}/reviewer/not-authorized`.
- `/{locale}/reviewer/not-authorized`: safe screen for authenticated non-reviewer
  or inactive accounts, with link back to login.
- `/{locale}/reviewer`: review queue (`Cases awaiting review`).
- `/{locale}/reviewer/cases/[caseId]`: case detail, documents, timeline, actions.
- `/{locale}/reviewer/history`: **My decisions** (own review actions and
  justifications).

## Authentication, session and guards

- Reviewer access token is kept in `sessionStorage` (via
  `src/lib/reviewer/session.ts`), never in cookies or `localStorage`.
- `src/components/reviewer/auth.tsx` wraps protected reviewer pages: if no token
  exists it redirects to `/{locale}/reviewer/login?returnTo=<current-path>`.
  Non-`bank_reviewer` or inactive profiles redirect to
  `/{locale}/reviewer/not-authorized`.
- Inactivity logout: `useInactivityLogout` logs out after 15 minutes by default,
  configurable with `NEXT_PUBLIC_REVIEWER_IDLE_MINUTES`, and resets on keyboard
  or pointer activity. Logout with expiry redirects to login with `?expired=1`
  and `returnTo`.
- API client `401` responses dispatch `reviewer:unauthorized`, which logs out
  to login with `expired=1` and `returnTo`.

## Queue (`/{locale}/reviewer`)

- Fetches `/api/platform/review/cases` with URL-synced filters (`src/lib/reviewer/filters.ts`):
  `status` (`OPEN` default or `RESOLVED`), `reason_code`, `origin`, `created_from`,
  `created_to`, `search`, `sort` (`created_at` default or `age`), `offset` (default
  `0`), `limit` (default `50`, clamped 1–100).
- Table on desktop and cards on narrow screens showing case id, client reference,
  masked national id, origin, reason labels, task status and **Open case** link.
- Polling refresh with pause when the document tab is hidden; manual refresh
  button; loading skeleton, error and empty states.
- Accessibility: axe-core checks run on the queue `main` in
  `e2e/reviewer.spec.ts` (`queueFilters` label ensures unique accessible name).

## Case detail (`/{locale}/reviewer/cases/[caseId]`)

Displays comparison data, stage timeline, `score_evaluation`, `internal_gates`,
risk indicators, task info and `allowed_actions` (`approve`, `reject`,
`request_resubmission`) from `/api/platform/review/cases/{case_id}`.

### Document viewer (`src/components/reviewer/document-image.tsx`)

- Fetches image content from
  `/api/platform/review/cases/{case_id}/documents/{document_id}/content` with
  the reviewer bearer token and renders an in-memory `blob:` object URL.
- Revokes the object URL when the component unmounts or the document changes.
- No download link/button; `<img draggable={false}>` with `onDragStart`
  `preventDefault()` and `referrerPolicy="no-referrer"`.
- Watermark overlay shows the reviewer's email (`reviewerEmail`).
- Click opens a lightbox with `Zoom in` / `Zoom out` (`scale(...)` transform) and
  close controls. Image load failure renders a friendly `documentUnavailable`
  message.

## Review actions and justifications

Action dialog (`src/components/reviewer/action-dialog.tsx`):
- Actions offered are filtered by `mapAllowedActions` to `approve`, `reject`,
  `request_resubmission` (resubmission includes a group selector: `id` Identity
  document or `biometric` Biometric).
- Approval displays a note that approval runs a fresh screening re-check.
- Justification is required for all three actions: trimmed length **10 to 1000**
  characters (`validateJustification` in `src/lib/reviewer/actions.ts`).
  `<textarea>` has `maxLength={1001}` so 1001 characters can be entered to show
  the too-long hint; Confirm is disabled while `validation` is non-null or while
  `busy` (double-submit guard).
- Privacy hint shown inside the dialog: do not paste national IDs or other
  personal data; text stays inside the platform and is never sent to the bank.
- Endpoints:
  - `POST /api/platform/review/cases/{case_id}/approve`
  - `POST /api/platform/review/cases/{case_id}/reject`
  - `POST /api/platform/review/cases/{case_id}/request-resubmission`

### Error mapping (`src/lib/reviewer/errors.ts`)

| API condition | Dialog message key | English copy |
| --- | --- | --- |
| `REVIEW_TASK_ALREADY_RESOLVED` (409) | `alreadyResolved` | Another reviewer already acted. Refresh this case. (+ `Refresh case` button) |
| `REVIEW_CASE_NOT_ACTIONABLE` | `notActionable` | This case is no longer actionable. Refresh the case. (+ `Refresh case` button) |
| `REVIEW_APPROVAL_BLACKLIST_NOT_CLEAR` | `screeningNotClear` | Approval was refused because the re-check was not clear. Review the updated case state. (+ `Refresh case` button) |
| `REVIEW_APPROVAL_RESCREEN_FAILED` | `rescreenFailed` | The re-check could not finish. The task remains open; try approval again. (+ `Retry approval` button) |
| `REVIEW_JUSTIFICATION_REQUIRED` | `justificationRequired` | A justification of 10 to 1000 characters is required. |
| HTTP 429 | `rateLimited` | Rate-limited message. |
| HTTP 401 | `sessionExpired` | Session expired message. |
| `status === 0` (network failure) | `networkError` | The request could not reach the platform. Check your connection and retry. |
| Anything else | `genericError` | The request could not be completed. Refresh and try again. |

Reason codes (`reason_code`) on cases are reviewer-facing only and are never
returned to the applicant client or shown on the Demo Bank.

## Notifications bell

`src/components/reviewer/notifications.tsx` (rendered in reviewer shell):
- Polls `/api/platform/review/notifications` periodically while the document is
  visible; pauses polling in hidden tabs; shows an unread badge count and a toast
  (`newNotification`) when a new item arrives.
- Clicking an item calls `POST /api/platform/review/notifications/{id}/read`
  (optimistically marks read) and navigates to
  `/{locale}/reviewer/cases/{case_id}`.
- **Mark all as read** calls `POST /api/platform/review/notifications/read-all`
  and marks all items read locally.

## My decisions (`/{locale}/reviewer/history`)

- Calls `GET /api/platform/review/my-decisions` with server-side
  `created_from` (`YYYY-MM-DDT00:00:00`), `created_to` (`YYYY-MM-DDT23:59:59`),
  `offset` (page size `50`), and `limit=50`.
- Action and outcome `<select>` filters and reason-code filter narrow the loaded
  page client-side. Note: changing `created_from`/`created_to` resets `offset` to
  `0`; changing action/outcome/reason filters does not refetch from server.
- Each row has a `<details>` disclosure to expand that reviewer's own
  justification text.

## Security and privacy notes

- `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY` and strict CSP headers
  come from `next.config.ts`. Images are rendered from authenticated in-memory
  blobs (never put in URL query strings).
- Never share reviewer credentials; all automated tests use synthetic accounts
  and mocked routes.
