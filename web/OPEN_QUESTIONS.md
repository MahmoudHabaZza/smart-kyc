# Open questions and contract discrepancies

1. `docs/frontend-guide.md` presents the bank launch URL as an illustrative
   `/start` URL and describes the token in the URL without naming the parameter.
   The backend implementation returns `/client/redeem?token=<one-time-token>`.
   The web client supports `token` and `launch_token` query names and strips
   either immediately.
2. The requested `/dev/start` behavior says Mock Bank `POST /applications`
   creates a verification session and returns a launch link. OpenAPI for the
   platform does not include Mock Bank routes, and `backend/mock_bank/app.py`
   defines `/applications` as a registration of `client_reference` and
   `failures_remaining`; its response is application metadata, not a launch
   URL. The web route does not fabricate one. A safe dev flow needs either a
   server-only development bank credential/configuration or a backend demo
   endpoint that creates the session and returns a launch URL.
3. The session progress response exposes `id_mismatched_fields` but no editable
   personal-information values. After a refresh, correction fields therefore
   cannot be prefilled without adding a scoped API response. This app keeps
   values only in memory and otherwise starts the correction form blank.
4. OpenAPI describes no upload-progress protocol. The displayed progress is
   staged around the request and is not a measured byte-transfer percentage.
5. The requested OpenAPI exhaustive state combinations are not expressible as
   a finite enum schema: several response fields are open strings and the
   guide supplies a recommended mapping. Unknown values safely map to help.
6. The backend default minimum age is 18, but `MIN_AGE_YEARS` is configurable.
   The client mirrors the documented default; the backend remains authoritative
   if an environment overrides it.
