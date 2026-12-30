# Backend limitations and future work

## Current limitations

- AI image quality, OCR, forgery, face matching and liveness use deterministic
  mock providers. Government and blacklist lookups also use fake records.
- Mock runs cannot establish OCR, face-match, liveness or forgery accuracy. They
  cannot establish production latency or service availability.
- No Flutter/web applicant UI, reviewer dashboard, production deployment,
  production ingress/TLS configuration or real bank integration is included.
- The untrusted client redirect is not authorization or decision proof. Banks
  must pull and verify the signed final decision on a trusted server.
- The audit outbox is a short-lived database trust window until a row is
  appended to the HMAC chain. A database superuser could alter pending rows.
- The four-hour recovery target is not a measured guarantee. Historical
  backup/restore results do not establish production recovery objectives.
- Historical mock-AI N=10 timings do not predict real-model performance. The
  recorded Step 13.3 load test did not sample peak pending outbox age.
- Demo-only keys and mock-data/failure-injection flags must not be production
  credentials or remain enabled in a production configuration.
- Five PostgreSQL integration tests skip on the host unless the integration
  flag and PostgreSQL are available. The Step 14.1 Compose suite ran all five
  successfully; that evidence is local to this session and does not establish
  production database behavior.
- The long webhook outage (`--webhook-down 8` with a runtime-only tiny
  backoff/scan override) did not reach a terminal delivery failure in
  the Step 15 session; the retry-then-success case
  (`--webhook-down 2`) passed with 3 delivery attempts. Permanent
  failure and requeue for a long outage still need a focused diagnosis.
- The full admin HTTP demo passed in this session (login, bank and API
  key creation with the raw key not printed, bank_reviewer creation,
  scoring config version update 1 -> 2 followed by a stale-version 409,
  fake mock record, admin stats including outbox metrics, signing-key
  list, bounded auditor export, and suspension of the throwaway admin).
- The explicit START_BIOMETRIC contract live print was not captured
  separately; the contract is asserted in
  `tests/test_review.py` and `tests/test_step7_id_verification.py`.
- The Step 15 load runs did not sample peak pending outbox age; the
  post-run health reported 0 pending / 0.0 s oldest age.
- Backup/restore passed in the Step 15 session (row counts matched,
  restored audit chain valid, elapsed 5.76 s); this does not establish
  production recovery objectives.
- Dependency audit (temporary venv, `pip-audit` 2.10.1, `uv.lock` set
  with `uvloop` excluded because uvloop 0.23.0 cannot build on Windows)
  found one known vulnerability: pillow 13.0.0
  (CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9; no fixed version published on
  PyPI). Accepted and mitigated: magic-byte type detection, size and
  pixel caps before decoding, JPEG re-encoding and metadata stripping
  are enforced in the image pipeline code, with the corresponding
  image-pipeline hardening tests (recorded 182 passed, 1 warning). The
  Linux container image includes uvloop.

## Future work

1. Integrate real, independently evaluated AI providers and real registry and
   screening services; create representative labeled accuracy/latency suites.
2. Build applicant and reviewer UIs with accessibility, mobile-browser, Arabic
   and English testing.
3. Provision banks/users/keys through controlled operations and verify
   production TLS, secret rotation, monitoring and incident handling.
4. Run the full PostgreSQL/container suite, migration cycle, smokes, backup
   restore and load checks on the target deployment.
5. Monitor outbox count/age and test alert thresholds, maximum lag and recovery
   behavior under database and worker outages.
6. Measure SLOs (availability, page/query timing, concurrency and restore
   duration) in a deployment representative of the intended environment.
