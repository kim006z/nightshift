## Inspiration

An on-call engineer at 3 a.m. has three jobs: decide whether the alert is real, find the evidence, and change production. An agent that does the first two well is worth having. An agent that does the third on its own is a liability. Almost every "AI SRE" demo I had seen acted confidently on noise, so the interesting design problem was not making an agent that acts — it was making an agent that can be *stopped*, and whose reasoning someone else can check afterwards.

Nightshift is built around that constraint. Its first decision is whether to speak at all. Its second is whether the evidence it has would survive a review. No action runs without a human, even when the agent is certain.

## What it does

An alert arrives with a service, a signal and a threshold. A coordinator routes it through specialist agents:

- **Triage** decides `act` or `silence`, naming the signal it used. If it leans towards silence, the coordinator fetches the runbook and the service's own logs and asks triage to confirm with that evidence in hand — silence is a citation, not a shrug.
- **Investigator** calls one read tool at a time — log search, metric series, deploys, runbooks, past cases, service ownership — until the evidence is sufficient. A tool call with missing arguments gets one repair turn with that tool's contract instead of burning the investigation budget on repeated failures.
- **Diagnostician** writes a hypothesis and a plan. Every claim must cite the `tool_call_id` that returned it; a confident paragraph with no tool call behind it is rejected.
- **Critic** approves or rejects, and a rejection sends the diagnosis back once with the problems listed.
- **Coordinator** checks the plan against the runbook's agreed action, opens an approval gate for the risk class, executes approved actions idempotently, and hands the case to **Scribe** for a memo.

Then the case goes into SQLite memory, so a repeat incident arrives with its own history attached.

## How we built it

A Python system with no framework and no SDK: `requests` against the Gemini REST API, a JSON schema per agent, and a state machine that refuses illegal transitions.

- `llm.py` — one call path: JSON mode, schema, validation, exactly one repair turn, retries with jittered exponential backoff on 429/500/503, `MAX_TOKENS` handled by retrying with a larger budget, and a model route (`gemini-3.1-flash-lite` → `gemini-flash-lite-latest`) so a rate limit moves down the ladder instead of failing the case.
- `agents.py` — five prompts, five schemas, five validators. Nothing else.
- `tools.py` — six read tools and three action tools. Risk classes belong to actions, not to the model's self-assessment: a rollback proposed as `risk: "read"` is silently upgraded to `destructive` and needs a destructive approver.
- `orchestrator.py` — the state machine, the budgets (steps, tokens, wall clock, replans), the approval gate, the runbook-policy check and the argument repair.
- `state.py` — phases and SQLite memory. `trace.py` — every event, in order, JSONL.
- `evaluate.py` — runs the scenario library against the live model and scores it.

The case room is a static page that replays the recorded traces: every model call with its token counts and latency, every tool call with its real result, every guardrail decision, every approval, and the handover. It is the same data the evaluation used, so a judge can audit the claim instead of trusting it.

## Challenges

**Structured output is not free.** Gemini's `responseSchema` will not accept a free-form `OBJECT`, which silently produced empty tool arguments and eight failed calls in the first run. Spelling out the union of every tool's arguments fixed it; the argument-repair turn covers the rest.

**Models ask for actions during investigation.** The first version let the explorer call `propose_action`, which is the planner's job. Splitting the catalog by risk (read tools only for the investigator) fixed both the behaviour and the token bill.

**The runbook disagrees sometimes.** A model with real evidence still proposed a rollback where the runbook prescribed a pod restart. Rather than hard-coding an answer, the coordinator emits a conflict event and gives the diagnostician one turn to follow the runbook or justify the deviation — both outcomes are recorded, and a judge can see which happened.

**Silence was the hardest case to get right.** The first implementation silenced on triage alone, which is a guess. Requiring evidence before silence changed the handover from "the alert looks harmless" to "runbook rb-cert says renewal is automatic at 14 days and this certificate has 21".

## Accomplishments

Eight incidents — bad deploy, certificate noise, connection-pool exhaustion, repeated OOM kills, a duplicate alert, a traffic peak, a feature-flag regression, and a database failover with no approver on shift — replayed against a live model:

- **8/8 correct action classes**, including the two where the right move was to do nothing;
- **7,777 tokens and 23.8 seconds per case** on a free-tier model (7.6 model calls, 3-11 per case);
- **4 human approvals** across the set — destructive actions never ran unapproved;
- **160 trace events** recorded, 32 tests passing without a key, CI green;
- every handover names the identifier a human needs: the deploy sha, the flag, the incident id, the runbook.

## What we learned

The hard part of an agent is not the prompt; it is the seam between "the model decided" and "the system did". Every guardrail that mattered was deterministic — a schema, a citation check, a risk table, a transition table, a budget — and none of them made the model worse. The model's job stayed narrow: read the evidence, propose the next move, write it down.

The second lesson is that the evaluation has to be able to fail. Two scenarios were deliberately written so that doing nothing is correct, and one so that the correct action is impossible without a human. A system that scores 8/8 by always acting would be a worse product than one that scores 7/8 and escalates when it should.

## What's next

Real connectors (Datadog, Prometheus, Kubernetes, a wiki) behind the same six read-tool signatures; a supervised mode where the gate waits for a real Slack approval; per-service risk policies instead of one table; and a replay mode that takes a customer's own incident history and re-scores the agent against it, so "reliability" means something for that team.
