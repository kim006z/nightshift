# Nightshift — architecture

Nightshift handles one incident at a time. This document is the map: what the
pieces are, what each one is allowed to do, and where the guardrails sit.

```
                      ┌──────────────────────────────────────────────┐
  alert ─────────────▶│ coordinator (orchestrator.py)                │
                      │  state machine · budgets · approval gate     │
                      └───┬───────────────┬──────────────┬───────────┘
                          │               │              │
                    ┌─────▼─────┐   ┌─────▼─────┐  ┌─────▼─────┐
                    │  triage   │   │investigator│  │diagnostician│
                    └─────┬─────┘   └─────┬─────┘  └─────┬─────┘
                          │               │              │
                          │         ┌─────▼──────┐  ┌────▼─────┐
                          │         │ tool layer │  │  critic  │
                          │         │ (tools.py) │  └────┬─────┘
                          │         └─────┬──────┘       │
                          │               │         ┌────▼─────┐
                          │               │         │  scribe  │
                          ▼               ▼         ▼          ▼
                      silence         logs · metrics  handover + memory
                      (checked)       runbooks · deploys      (SQLite)
```

## The pieces

| File | Responsibility | Does not |
|---|---|---|
| `orchestrator.py` | case state machine, budgets, approval gate, runbook policy check | call tools to change anything itself |
| `agents.py` | prompts, JSON schemas, validators | touch the network |
| `llm.py` | Gemini calls, retries, structured output, model routing | decide anything |
| `tools.py` | six read tools, three action tools, risk classes, idempotency | write outside the simulated world |
| `state.py` | phase machine and SQLite memory | know about models |
| `trace.py` | JSONL trace of every event | filter what it records |
| `evaluate.py` | scoring over the scenario library | change the system it scores |

## The case state machine

```
new ─▶ triaged ─┬─▶ silenced
                └─▶ investigating ─▶ diagnosed ─▶ awaiting_approval ─▶ approved ─▶ executing ─▶ closed
                            │                │              │
                            └────────────────┴──────────────┴────────▶ escalated
                                                                      └─▶ degraded
```

Transitions are declared in `state.py:ALLOWED`. A move that is not in the table
raises, so an agent cannot, for example, jump from `new` to `closed`.

## Guardrails, and what each one protects against

1. **Structured output + one repair turn** (`llm.complete_json`). Models return
   prose, truncated JSON or the wrong shape; each agent's payload is validated,
   and an invalid reply gets exactly one repair attempt before the case degrades.
2. **Citation check** (`agents.validate_diagnosis`). Every claim must cite a
   `tool_call_id` that exists in the findings. This is the anti-hallucination
   gate: a confident paragraph with no tool call behind it is rejected.
3. **Risk classes are a property of the action** (`tools.ACTION_MIN_RISK`). A
   rollback proposed with `risk: "read"` is silently upgraded to `destructive`,
   and then needs a `destructive` approver.
4. **Approval gate** (`orchestrator` + `tools.approve`). No action executes
   without an approval record whose approver is allowed for that risk class.
   When the policy has no approver available, the case escalates instead.
5. **Runbook policy reconciliation**. The runbook carries the team's agreed
   action (`preferred_action`). If the plan disagrees, the diagnostician gets
   one turn to follow it or justify the deviation, and both are recorded.
6. **Required evidence**. The coordinator fetches the runbook before planning
   and, for silence decisions, fetches the runbook *and* the service's logs, then
   asks triage to confirm with that evidence in hand. Silence is a decision with
   a citation, not a shrug.
7. **Argument repair** (`orchestrator` + `tools.args_json_schema`). A tool call
   missing arguments gets one repair turn with that tool's contract instead of
   burning the investigation budget on repeated failures.
8. **Budgets** (`config.Budgets`). Step, token, wall-clock and replan limits.
   Exceeding one ends the case as `degraded` with a handover that says why.
9. **Idempotency**. A proposal's id is a hash of its content; executing it twice
   returns `already_executed` instead of restarting a pod twice.
10. **Model routing** (`llm.RoutedModel`). Free-tier 429s and timeouts move the
    call down a route (`gemini-3.1-flash-lite` → `gemini-flash-lite-latest`)
    instead of failing the case.

## Why the environment is simulated

The tool layer is the seam. `search_logs`, `query_metrics`, `recent_deploys`,
`find_runbook`, `similar_cases` and `describe_service` are functions over a
scenario's world; `propose_action`, `execute_action` and `escalate` mutate that
world and record outcomes. Pointing Nightshift at a real stack means
reimplementing those functions against Datadog, Prometheus, Kubernetes and a
wiki — the agents, schemas, guardrails and traces do not change, which is the
whole reason they are separated this way.

## Memory

`state.Memory` is a SQLite table of resolved cases (`signature`, `summary`,
`resolution`, `outcome`). `similar_cases` retrieves it with BM25 so a repeat
incident arrives with its own history attached. In the recorded runs the table
is populated as cases close; a production deployment would keep it across
shifts.

## What the evaluation actually measures

`nightshift evaluate` runs every scenario against the live model and reports:

- **action class correct** — did the case end in the action the incident needed,
  scored against a hand-written expectation, not against itself;
- **evidence named** — does the handover contain the identifier a human needs
  (deploy sha, flag, incident id, runbook id);
- **approvals** — a destructive action with zero approvals would be a failure
  even if the action matched;
- **tokens, model calls, wall clock** — the cost of one case.

See `docs/eval.md` for the current scorecard and `docs/runs/` for the raw traces
it was built from.
