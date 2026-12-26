# Backend architecture

This document describes the backend and its recorded decisions. It does not
describe a shipped client or production deployment.

## Components

```mermaid
flowchart LR
  BankApp[Bank app] --> BankServer[Bank server]
  BankServer -->|bank key| API[FastAPI]
  Applicant[Applicant browser or future app] -->|one-time launch token, then client JWT| API
  Reviewer[Reviewer dashboard client] -->|platform JWT| API
  API --> PG[(PostgreSQL)]
  API --> Redis[(Redis)]
  API --> Store[Encrypted document storage]
  API -->|after-commit task| Queue[Celery queues]
  Queue --> AIWorker[AI worker: mock providers]
  Queue --> Worker[Default worker]
  Beat[Celery Beat] --> Queue
  API --> Outbox[(Audit outbox)]
  Worker --> Outbox
  Outbox --> Audit[(Append-only HMAC audit chain)]
  Worker -->|signed callback| MockBank[Development mock bank]
  BankServer -->|pull final decision| API
```

The `mock_bank` receiver is an independent FastAPI process with its own
development SQLite store and public-key verification. It is not an applicant
client and receives no platform private key.

## End-to-end sequence

```mermaid
sequenceDiagram
  participant B as Bank server
  participant A as FastAPI
  participant C as Applicant client
  participant W as Celery workers
  participant R as Reviewer
  participant M as Mock bank
  B->>A: Create session with bank API key
  A-->>B: Session ID and one-time launch URL/token
  C->>A: Redeem one-time token
  A-->>C: Client JWT
  C->>A: Read localized notice and record consent
  C->>A: Submit personal information and ID image
  A->>W: After-commit ID pipeline dispatch
  W->>A: Persist stage results and progress
  C->>A: Start biometric and upload selfie
  A->>W: After-commit biometric and automated dispatch
  alt Case needs human review
    A-->>R: Tenant-scoped review task/notification
    R->>A: Approve, reject, or request resubmission
    A->>W: Resume pipeline or sign decision
  else Clean automated result
    W->>A: Persist decision result
  end
  A->>A: Sign terminal decision with Ed25519
  A->>A: Queue audit event transactionally in audit_outbox
  A->>M: Deliver signed decision with retry policy
  B->>A: Pull final decision
  A-->>B: Canonical payload and signature
  A-->>C: Generic progress and untrusted redirect hint
```

## State machine

```mermaid
stateDiagram-v2
  [*] --> initiated
  initiated --> consumed: launch redeemed
  consumed --> consent_pending
  consent_pending --> consented: accepted
  consent_pending --> cancelled_consent_declined: declined
  consented --> personal_info_submitted
  personal_info_submitted --> linked_to_case
  linked_to_case --> id_verification_in_progress
  id_verification_in_progress --> id_verification_passed
  id_verification_in_progress --> resubmission_required
  id_verification_passed --> biometric_awaiting_selfie
  biometric_awaiting_selfie --> biometric_verification_in_progress
  biometric_verification_in_progress --> biometric_verification_passed
  biometric_verification_in_progress --> resubmission_required
  biometric_verification_passed --> automated_verification_in_progress
  automated_verification_in_progress --> automated_checks_passed
  automated_verification_in_progress --> rejected: direct hard rejection
  automated_verification_in_progress --> pending_manual_review
  automated_checks_passed --> decision_in_progress
  decision_in_progress --> verified
  decision_in_progress --> pending_manual_review
  pending_manual_review --> id_verification_in_progress: ID resubmission
  pending_manual_review --> biometric_verification_in_progress: biometric resubmission
  pending_manual_review --> verified: reviewer approval
  pending_manual_review --> rejected: reviewer rejection
  resubmission_required --> id_verification_in_progress
  resubmission_required --> biometric_verification_in_progress
```

This is a readable overview; authoritative transition guards are in
`app/modules/cases/state_machine.py` and
`app/modules/sessions/state_machine.py`.

## Data model and ownership

- **Tenant-owned:** verification sessions/cases, personal information, stage
  attempts/results, document metadata, decisions/delivery rows, reviewer tasks,
  actions, notifications/read receipts and per-bank scoring configuration.
- **Platform-managed:** banks, users, bank API keys, audit chain/head, admin
  mock reference records, and system-wide configuration.
- **External storage:** document bytes are outside PostgreSQL under opaque keys;
  database metadata remains tenant-scoped. The mock bank owns a separate SQLite
  database and its own delivery records.

`app/db/tenancy.py`, `app/db/models.py`, and `docs/data-ownership.md` describe
ownership and scope guards.

## Tenancy, encryption and audit

- Tenant identity comes from authenticated persisted bank/reviewer records and
  tenant scopes fail closed when bank context is absent.
- PII fields use versioned authenticated encryption. National-ID lookup uses a
  separate keyed HMAC blind index. Document bytes use envelope encryption with
  per-file data keys wrapped by a distinct storage key ring.
- Audit entries are sanitized, sequence-numbered HMAC-chain entries. PostgreSQL
  triggers prevent mutation/deletion of chained rows. The audit outbox inserts
  business events in the business transaction; a chainer creates durable hash
  chain entries in sequence. Until chaining, pending outbox data remains inside
  the database trust boundary.
- Decisions use canonical payloads signed by Ed25519 key IDs. Callback and bank
  pull carry the signed decision contract; the client redirect is only a
  generic hint.

## Deliberate diagram deviations

- Blacklist screening precedes government lookup, so a known blacklist hit can
  be rejected without querying the government mock. The flow guide identifies
  this as a deviation from Activity Diagram 4.
- Manual review is an out-of-diagram side flow from ID, biometric, automated,
  scoring, or signing problems. Approval re-screens blacklist status;
  resumption depends on saved review origin. See `docs/flow-mapping.md` and
  `docs/review.md`.
- Client-facing outcomes omit internal government, screening and scoring
  reasons to prevent tipping-off. Recoverable form/upload failures use stable
  codes and generic guidance; final rejection stays generic.
