# Nightshift

**An on-call agent that knows when not to page you.**

Nightshift is a multi-agent incident responder. An alert arrives; a coordinator routes it through specialist agents that read logs, metrics, deploys and runbooks, forms a hypothesis with cited evidence, and then either does nothing (because the alert is noise), prepares a mitigation that a human approves in one tap, or escalates with a handover memo. Every step — model call, tool call, guardrail rejection, approval — is recorded, so the same run can be replayed, audited and scored.

Built for the **Zyrelyx Global AI Hackathon** (December 2026).

- Live case room (replays of real runs): https://kim006z.github.io/nightshift/
- Demo video (screen recording of the live case room, 2:05): https://youtu.be/UL7ofiT7zfI
- Evaluation: `docs/eval.md` · Architecture: `docs/architecture.md`

---

## Why an incident responder

On-call is where an agent's judgment is worth the most and where a careless agent is worth the least. Three things make it hard, and they are the three things an agent framework usually skips:

1. **Most alerts are noise.** An agent that acts on all of them is worse than a pager. Nightshift's first decision is whether to speak at all, and that decision is scored.
2. **Every action is a production change.** Reading is free; restarting a database is not. Nightshift separates read tools from action tools, and no action runs without an approval token from a human — even when the agent is certain.
3. **The evidence has to be checkable.** "CPU looks high" is not a diagnosis. Every claim in a hypothesis must cite a tool call id that actually returned that data, and a critic agent rejects the plan otherwise.

## What it does, step by step

```
alert ──▶ triage ──▶(silence)──▶ case closed, nobody paged
              │
              └──▶ investigation loop ──▶ hypothesis (cited) ──▶ plan
                        │  tools: search_logs, query_metrics,         │
                        │  recent_deploys, find_runbook,              │
                        │  similar_cases                              │
                        │                                             ▼
                        └──▶ guard ──▶ approve? ──▶ execute ──▶ scribe ──▶ handover + memory
                                        └──▶ reject ──▶ replan (bounded)
```

- **Coordinator** owns the case state machine, the step/token/latency budgets and the stop conditions.
- **Triage** decides `act` / `silence`, with a justification that names the signal it used.
- **Investigator** picks the next tool to call, one at a time, and writes down what it learned.
- **Diagnostician** builds a hypothesis and a plan, citing `tool_call_id`s for every claim.
- **Critic** validates the plan mechanically (schema, citation existence, risk class, blast radius) and can reject it back to the diagnostician.
- **Scribe** writes the handover memo and stores the case in memory so the next similar incident starts warmer.

## Engineering notes

- **Structured outputs, not prose.** Every agent returns JSON validated against a schema; an invalid reply gets one repair attempt, then the deterministic fallback path takes over.
- **Fault tolerance.** HTTP 429/500/503 are retried with exponential backoff and jitter, honouring `Retry-After`. A model call that fails four times degrades the case to "handover memo + escalate" rather than crashing the run.
- **Budgets.** Each case has a step budget, a token budget and a wall-clock budget. Exceeding one produces a partial result with an explicit reason, never a silent hang.
- **Approval gate.** Action tools take a proposal id; `execute_action` refuses without a matching approval record whose approver is in the policy for that risk class.
- **Idempotency.** Actions carry a deterministic key (`case:action:target`), so a retry after a timeout cannot restart the same pod twice.
- **Memory.** SQLite holds case summaries; `similar_cases` retrieves them with BM25 so a repeat incident inherits its resolution.
- **Traces.** Every run writes a JSONL trace (also loadable in the case room): step, agent, prompt hash, model, tokens, latency, tool call, result id, guardrail event.
- **Evaluation.** Eight scenarios with a known correct action class (`silence`, `mitigate`, `rollback`, `escalate`, `approve`) score the system end to end: accuracy, wrong actions, approvals, tokens, latency.

## Running it

```bash
pip install -r requirements.txt
export GOOGLE_API_KEY=...            # Gemini, free tier is enough

python -m nightshift run alert-001            # one case, verbose trace
python -m nightshift run --all                # every scenario
python -m nightshift evaluate                  # scorecard (docs/eval.md)
python -m nightshift replay docs/runs/alert-001.json   # replay a recorded run
```

No key? The repo ships recorded runs (`docs/runs/`) and the case room replays them; the test suite uses a fake model so `pytest` needs no credentials.

## What is real, and what is simulated

- The **model calls are real** — Gemini, live, with the retry/validation paths exercised. Recorded runs in `docs/runs/` are actual executions, not mockups.
- The **environment is simulated**: logs, metrics, deploys and runbooks are a bundled dataset, and `execute_action` mutates a scenario world instead of your cluster. Swapping in a real observability stack means implementing six functions in `nightshift/tools.py`; the agent layer does not change.
- **Costs**: free-tier Gemini. A full 8-scenario evaluation is about sixty model calls.

## License

MIT © Junghyun Kim
