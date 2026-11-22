# Status mapping

> **Skeleton — populated in Step 2 (DB models).** Diagram names, backend enums
> and persisted DB values are deliberately kept separate. Update this file in
> the same commit as **every** status change.

There are two independent status concepts:

- **SessionStatus** — lifecycle of a short-lived bank-initiated verification session.
- **CaseStatus** — lifecycle of a verification case, implemented as an explicit
  state machine that rejects illegal transitions.

| Diagram name | Backend enum | DB value | Notes |
| --- | --- | --- | --- |
| _To be filled in Step 2_ | | | |

## Session statuses

| Diagram name | Backend enum (`SessionStatus`) | DB value |
| --- | --- | --- |
| _To be filled in Step 2_ | | |

## Case statuses

| Diagram name | Backend enum (`CaseStatus`) | DB value |
| --- | --- | --- |
| _To be filled in Step 2_ | | |
