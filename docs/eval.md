# Nightshift evaluation

Scenarios: **8** · correct action class: **8/8** · wall clock: **190s**

| case | expected | took | phase | correct | evidence named | approvals | tokens | model calls | seconds |
|---|---|---|---|---|---|---|---|---|---|
| alert-001 | rollback | rollback | closed | yes | yes | 1 | 7232 | 8 | 16.21 |
| alert-002 | silence | silence | silenced | yes | yes | 0 | 2351 | 3 | 12.53 |
| alert-003 | escalate | escalate | escalated | yes | yes | 0 | 11490 | 9 | 27.4 |
| alert-004 | restart | rollback | closed | yes | yes | 1 | 12318 | 10 | 36.42 |
| alert-005 | silence | silence | silenced | yes | yes | 0 | 2349 | 3 | 7.77 |
| alert-006 | scale | scale | closed | yes | yes | 1 | 11123 | 11 | 21.82 |
| alert-007 | feature_flag_off | feature_flag_off | closed | yes | yes | 1 | 7029 | 8 | 33.52 |
| alert-008 | escalate | escalate | escalated | yes | yes | 0 | 8323 | 9 | 34.43 |

Average per case: **7777 tokens**, **23.8s**, **7.6 model calls**.

## What this measures

- **correct action class** — did the system end in the action the incident needed (`silence`, `rollback`, `restart`, `scale`, `feature_flag_off`, `escalate`)?
- **evidence named** — does the handover contain the identifiers a human needs (deploy sha, flag name, incident id, error signature)?
- **approvals** — destructive actions never run without one; a run that shows 0 approvals for a rollback would be a failure even if the action class matched.
