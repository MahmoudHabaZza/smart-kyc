# Demo Bank presenter script

The Demo Bank is a web stand-in for the bank's mobile app. It is gated by
`NEXT_PUBLIC_DEMO_BANK=true` and off by default in production builds.

## Steps for each outcome

1. Open `/demo-bank` (default locale) or `/ar/demo-bank`.
2. The home screen shows a button `Open new account`.
3. Click it: a server-side route handler calls the mock bank
   `POST /applications` (server-side env `MOCK_BANK_URL`) and redirects the
   browser to the returned `verification_url`.
4. The mock bank registers the client return URL as
   `MOCK_BANK_RETURN_URL` (default `https://bank.example.test/return`), so
   the return page path is `/return` (untrusted hints only: `session_id` and
   `outcome` from the query are ignored for the decision).
5. The return page polls a server-side route handler for the mock bank
   `GET /decisions/{session_id}` (with backoff) and shows the result from
   the SIGNED decision:
   - verified: show a `signature verified` badge when the mock bank
     reports it.
   - rejected: show a generic message only; never reasons.
   - pending review: keep polling (backoff), allow coming back later.
   - cancelled: show the cancelled message.

## Talking points

- The demo bank is mocked: the bank side is the real mock bank service.
- The browser redirect is not a decision channel; decisions are read from
  the signed pull decision.
- Real banks use their own client web base URL to create the absolute
  launch link.

## Expected screens

- verified, rejected (generic), pending review then reviewer approval,
  resubmission, session expired, language switch (ar/en), and the mocked
  bank responses for each.
