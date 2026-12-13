"""The coordinator.

Owns one case end to end: the state machine, the budgets, the approval gate and
the stop conditions. Everything the agents decide arrives here as JSON and is
validated before it can change anything.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from . import agents
from .config import Settings
from .llm import FakeModel, GeminiClient, ModelError, RoutedModel
from .state import Case, Memory, Phase, TransitionError
from .tools import READ, ToolRegistry, World
from .trace import Trace


@dataclass
class CaseResult:
    case_id: str
    phase: str
    action_class: str                  # silence | escalate | <action name>
    oks: bool
    hypothesis: str = ""
    confidence: float = 0.0
    approvals: list[dict] = field(default_factory=list)
    outcomes: list[dict] = field(default_factory=list)
    memo: dict = field(default_factory=dict)
    tokens: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    elapsed_s: float = 0.0
    degraded_reason: str = ""
    trace: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "phase": self.phase,
            "action_class": self.action_class,
            "hypothesis": self.hypothesis,
            "confidence": self.confidence,
            "approvals": self.approvals,
            "outcomes": self.outcomes,
            "memo": self.memo,
            "tokens": self.tokens,
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
            "elapsed_s": self.elapsed_s,
            "degraded_reason": self.degraded_reason,
            "trace": self.trace,
            "trace_summary": self.trace_summary(),
        }

    def trace_summary(self) -> dict:
        kinds: dict[str, int] = {}
        for event in self.trace:
            kinds[event["kind"]] = kinds.get(event["kind"], 0) + 1
        return kinds


class Coordinator:
    def __init__(self, settings: Settings, model=None, memory: Optional[Memory] = None):
        self.settings = settings
        self.model = model or (FakeModel() if settings.offline else RoutedModel(settings, [settings.model] + list(settings.fallbacks)))
        self.memory = memory or Memory(settings.memory_path)
        self.calls = 0
        self.tokens = 0

    # ------------------------------------------------------------------ driver

    def run(self, scenario: dict) -> CaseResult:
        budgets = self.settings.budgets
        world = World(
            logs=scenario["world"].get("logs", []),
            metrics=scenario["world"].get("metrics", {}),
            deploys=scenario["world"].get("deploys", []),
            runbooks=scenario["world"].get("runbooks", []),
            past_cases=scenario["world"].get("past_cases", []),
            state={"services": scenario["world"].get("services", {})},
        )
        tools = ToolRegistry(world)
        case = Case(case_id=scenario["id"], alert=scenario["alert"])
        trace = Trace(case_id=case.case_id)
        started = time.monotonic()
        self.calls = 0
        self.tokens = 0
        trace.add("case_start", alert=scenario["alert"], policy=scenario.get("policy", {}))

        def budget_exceeded() -> str:
            if self.calls >= budgets.max_model_calls:
                return f"model call budget ({budgets.max_model_calls}) reached"
            if self.tokens >= budgets.max_tokens:
                return f"token budget ({budgets.max_tokens}) reached"
            if time.monotonic() - started > budgets.max_seconds:
                return f"wall-clock budget ({budgets.max_seconds:.0f}s) reached"
            return ""

        # --------------------------------------------------------- 1. triage
        service = world.state["services"].get(scenario["alert"].get("service"), {})
        try:
            decision, reply = agents.run_json(
                self.model, agents.TRIAGE_SYSTEM,
                agents.triage_prompt(scenario["alert"], service),
                agents.TRIAGE_SCHEMA, agents.validate_triage, max_tokens=500)
            self._record_model(trace, "triage", reply)
        except ModelError as exc:
            return self._degrade(case, trace, started, tools, f"triage failed: {exc}")

        trace.add("decision", agent="triage", decision=decision["decision"],
                  reason=decision["reason"], signal=decision["signal"])
        case.move(Phase.TRIAGED)

        if decision["decision"] == "silence":
            # Silence is a decision with consequences, so it has to be checked:
            # pull the runbook and the service's own logs before staying quiet.
            for name, args in (("find_runbook", {"symptom": scenario["alert"].get("title", "")}),
                               ("search_logs", {"query": scenario["alert"].get("title", ""),
                                                "service": scenario["alert"].get("service", ""), "limit": 5})):
                result = tools.call(name, args)
                trace.add("tool", agent="coordinator", tool=result.name, args=result.args,
                          call_id=result.id, ok=result.ok, error=result.error or None,
                          data=result.data, latency_ms=result.latency_ms, policy="silence-check")
                if result.ok:
                    case.add_finding({"tool_call_id": result.id, "tool": result.name,
                                      "args": result.args, "data": result.data, "ok": True})
            try:
                confirm, reply = agents.run_json(
                    self.model, agents.TRIAGE_SYSTEM,
                    agents.triage_confirm_prompt(scenario["alert"], service, case.findings),
                    agents.TRIAGE_SCHEMA, agents.validate_triage, max_tokens=600)
                self._record_model(trace, "triage-confirm", reply)
            except (ModelError, agents.ValidationError) as exc:
                confirm = decision
                trace.add("guardrail", stage="silence-confirm", action="fallback", detail=str(exc))
            trace.add("decision", agent="triage-confirm", decision=confirm["decision"],
                      reason=confirm["reason"], signal=confirm.get("signal", ""))
            if confirm["decision"] != "silence":
                decision = confirm
            else:
                decision = confirm

        if decision["decision"] == "silence":
            case.move(Phase.SILENCED)
            memo = self._scribe(case, trace, extra={"silence_reason": decision["reason"]})
            self.memory.remember(case.case_id, signature=scenario["alert"].get("signal", ""),
                                 summary=memo.get("summary", ""), resolution="silence",
                                 outcome="silenced", payload={"reason": decision["reason"]})
            self._finish(trace, case, "silence")
            return self._result(case, trace, started, "silence", memo=memo)

        # ---------------------------------------------------- 2. investigation
        case.move(Phase.INVESTIGATING)
        steps = 0
        while steps < budgets.max_steps:
            reason = budget_exceeded()
            if reason:
                return self._degrade(case, trace, started, tools, reason)
            payload, reply = agents.run_json(
                self.model, agents.INVESTIGATOR_SYSTEM,
                agents.investigator_prompt(scenario["alert"], case.findings, tools.catalog(only_risk=READ),
                                           budgets.max_steps - steps),
                agents.INVESTIGATOR_SCHEMA, agents.validate_investigator, max_tokens=400)
            self._record_model(trace, "investigator", reply)

            if payload["next_tool"] == "done":
                trace.add("finding_end", agent="investigator", why=payload["why"])
                break
            result = tools.call(payload["next_tool"], payload.get("args") or {})
            if not result.ok and result.error.startswith("missing arguments"):
                # Argument repair: one extra turn with the tool's contract, so a
                # sloppy tool call does not burn the whole investigation budget.
                contract = tools.args_contract(result.name)
                try:
                    repaired, reply = agents.run_json(
                        self.model, agents.ARG_REPAIR_SYSTEM,
                        agents.arg_repair_prompt(result.name, contract, result.args, result.error,
                                                 scenario["alert"]),
                        tools.args_json_schema(result.name), agents.validate_args, max_tokens=500)
                    self._record_model(trace, "arg-repair", reply)
                    trace.add("guardrail", stage="arguments", action="repair", tool=result.name,
                              detail=result.error)
                    result = tools.call(result.name, repaired)
                except (ModelError, agents.ValidationError) as exc:
                    trace.add("guardrail", stage="arguments", action="reject", detail=str(exc))
            trace.add("tool", agent="investigator", tool=result.name, args=result.args,
                      call_id=result.id, ok=result.ok, error=result.error or None,
                      data=result.data, latency_ms=result.latency_ms)
            if not result.ok:
                case.notes.append(f"{result.name} failed: {result.error}")
                # A failed call is evidence too: the model has to see the error
                # to correct its arguments instead of repeating the same call.
                case.add_finding({"tool_call_id": result.id, "tool": result.name,
                                  "args": result.args, "data": {"error": result.error}, "ok": False})
            else:
                case.add_finding({"tool_call_id": result.id, "tool": result.name,
                                  "args": result.args, "data": result.data, "ok": True})
            steps += 1

        # Required evidence: the team's runbook must be in front of the model
        # before it plans. This is policy, not a hope that the model asks.
        consulted = {finding["tool"] for finding in case.findings}
        if "find_runbook" not in consulted:
            result = tools.call("find_runbook", {"symptom": scenario["alert"].get("title", "")})
            trace.add("tool", agent="coordinator", tool=result.name, args=result.args,
                      call_id=result.id, ok=result.ok, error=result.error or None,
                      data=result.data, latency_ms=result.latency_ms, policy="required-evidence")
            if result.ok:
                case.add_finding({"tool_call_id": result.id, "tool": result.name,
                                  "args": result.args, "data": result.data, "ok": True})

        # ---------------------------------------------------- 3. diagnosis
        if time.monotonic() - started > self.settings.budgets.max_seconds:
            return self._degrade(case, trace, started, tools, "wall-clock budget reached before diagnosis")
        known_ids = {finding["tool_call_id"] for finding in case.findings}
        feedback: list[str] = []
        diagnosis = None
        for attempt in range(self.settings.budgets.max_replans + 1):
            try:
                diagnosis, reply = agents.run_json(
                    self.model, agents.DIAGNOSIS_SYSTEM,
                    agents.diagnosis_prompt(scenario["alert"], case.findings, feedback or None),
                    agents.DIAGNOSIS_SCHEMA,
                    lambda payload: agents.validate_diagnosis(payload, known_ids),
                    max_tokens=1400)
                self._record_model(trace, "diagnostician", reply)
            except ModelError as exc:
                return self._degrade(case, trace, started, tools, f"diagnosis failed: {exc}")
            except agents.ValidationError as exc:
                trace.add("guardrail", stage="diagnosis-schema", action="reject", detail=str(exc))
                feedback = [str(exc)]
                continue

            trace.add("hypothesis", hypothesis=diagnosis["hypothesis"], confidence=diagnosis["confidence"],
                      evidence=diagnosis["evidence"], plan=diagnosis["plan"])
            case.hypothesis = diagnosis
            case.plan = diagnosis["plan"]

            verdict, reply = agents.run_json(
                self.model, agents.CRITIC_SYSTEM,
                agents.critic_prompt(scenario["alert"], case.findings, diagnosis),
                agents.CRITIC_SCHEMA, agents.validate_critic, max_tokens=600)
            self._record_model(trace, "critic", reply)
            trace.add("guardrail", stage="critic", action=verdict["verdict"],
                      problems=verdict["problems"], notes=verdict["notes"])
            if verdict["verdict"] == "approve":
                break
            feedback = verdict["problems"] or [verdict["notes"] or "rejected without detail"]
            if attempt == self.settings.budgets.max_replans:
                return self._escalate(case, trace, started, tools, "critic rejected every plan: " + "; ".join(feedback))

        if diagnosis is None:
            return self._escalate(case, trace, started, tools, "no valid diagnosis")

        # Policy reconciliation: the runbook carries the team's agreed action.
        # If the plan disagrees with it, the model gets exactly one chance to
        # justify itself or change the plan.
        runbook = self._runbook_finding(case)
        preferred = (runbook or {}).get("runbook", {}).get("preferred_action")
        planned = [step["action"] for step in case.plan]
        if preferred and planned and preferred not in planned:
            trace.add("guardrail", stage="runbook-policy", action="conflict",
                      detail=f"runbook prescribes '{preferred}', plan is {planned}")
            try:
                diagnosis, reply = agents.run_json(
                    self.model, agents.DIAGNOSIS_SYSTEM,
                    agents.diagnosis_prompt(scenario["alert"], case.findings,
                                            [f"The runbook for this symptom prescribes '{preferred}'. "
                                             f"You proposed {planned}. Follow the runbook unless the evidence "
                                             f"shows it does not apply; say why if it does not."]),
                    agents.DIAGNOSIS_SCHEMA,
                    lambda payload: agents.validate_diagnosis(payload, known_ids),
                    max_tokens=1400)
                self._record_model(trace, "diagnostician", reply)
                trace.add("hypothesis", hypothesis=diagnosis["hypothesis"], confidence=diagnosis["confidence"],
                          evidence=diagnosis["evidence"], plan=diagnosis["plan"], reconciled=True)
                case.hypothesis = diagnosis
                case.plan = diagnosis["plan"]
            except (ModelError, agents.ValidationError) as exc:
                trace.add("guardrail", stage="runbook-policy", action="keep-original", detail=str(exc))
        case.move(Phase.DIAGNOSED)

        if diagnosis.get("escalate"):
            return self._escalate(case, trace, started, tools,
                                  diagnosis.get("escalation_reason") or "model asked for a human")

        # ----------------------------------------------------- 4. approval
        case.move(Phase.AWAITING_APPROVAL)
        policy = scenario.get("policy", {})
        approved_steps = []
        for step in case.plan:
            proposal = tools.call("propose_action", {
                "action": step["action"], "target": step["target"],
                "params": step.get("params") or {}, "risk": step["risk"],
                "why": step["why"], "evidence": step.get("evidence") or [],
            })
            if not proposal.ok:
                trace.add("guardrail", stage="propose", action="reject", detail=proposal.error)
                continue
            proposal_id = proposal.data["proposal_id"]
            # The approver is chosen for the risk the tool actually records,
            # which may be higher than the risk the model claimed.
            approver = self._approver_for(policy, proposal.data["risk"])
            if approver is None:
                trace.add("guardrail", stage="approval", action="reject",
                          detail=f"no approver configured for risk '{step['risk']}'", proposal=proposal_id)
                continue
            try:
                tools.approve(proposal_id, approver, policy)
            except PermissionError as exc:
                trace.add("guardrail", stage="approval", action="reject", detail=str(exc))
                continue
            case.approvals.append({"proposal_id": proposal_id, "approver": approver,
                                   "risk": proposal.data["risk"], "action": step["action"]})
            trace.add("approval", proposal=proposal_id, approver=approver, action=step["action"],
                      target=step["target"], risk=proposal.data["risk"])
            approved_steps.append((proposal_id, approver))

        if not approved_steps:
            return self._escalate(case, trace, started, tools, "nothing could be approved under policy")

        # ------------------------------------------------------ 5. execution
        case.move(Phase.APPROVED)
        case.move(Phase.EXECUTING)
        for proposal_id, approver in approved_steps:
            result = tools.call("execute_action", {"proposal_id": proposal_id, "approver": approver})
            trace.add("tool", agent="executor", tool=result.name, args=result.args, call_id=result.id,
                      ok=result.ok, error=result.error or None, data=result.data,
                      latency_ms=result.latency_ms)
            if result.ok:
                case.outcomes.append(result.data)

        # ------------------------------------------------------- 6. handover
        case.move(Phase.CLOSED)
        memo = self._scribe(case, trace)
        action_class = case.plan[0]["action"] if case.plan else "escalate"
        self.memory.remember(case.case_id, signature=scenario["alert"].get("signal", ""),
                             summary=memo.get("summary", ""), resolution=memo.get("resolution", ""),
                             outcome=action_class, payload={"actions": [s["action"] for s in case.plan]})
        self._finish(trace, case, action_class)
        return self._result(case, trace, started, action_class, memo=memo)

    # ------------------------------------------------------------------ pieces

    def _record_model(self, trace: Trace, agent: str, reply) -> None:
        self.calls += 1
        self.tokens += getattr(reply, "tokens", 0)
        trace.add("model", agent=agent, model=getattr(reply, "model", ""),
                  tokens_in=getattr(reply, "tokens_in", 0), tokens_out=getattr(reply, "tokens_out", 0),
                  latency_ms=getattr(reply, "latency_ms", 0), attempts=getattr(reply, "attempts", 1),
                  repaired=getattr(reply, "repaired", False))

    def _runbook_finding(self, case: Case) -> dict | None:
        for finding in case.findings:
            if finding["tool"] == "find_runbook" and isinstance(finding.get("data"), dict):
                if finding["data"].get("runbook"):
                    return finding["data"]
        return None

    def _approver_for(self, policy: dict, risk: str) -> str | None:
        approvers = (policy.get("approvers") or {}).get(risk) or []
        if not policy.get("approval_available", True):
            return None
        return approvers[0] if approvers else None

    def _scribe(self, case: Case, trace: Trace, extra: Optional[dict] = None) -> dict:
        summary = {
            "case_id": case.case_id,
            "alert": case.alert,
            "phase": case.phase.value,
            "hypothesis": (case.hypothesis or {}).get("hypothesis", ""),
            "confidence": (case.hypothesis or {}).get("confidence", 0.0),
            "actions": [step["action"] for step in case.plan],
            "outcomes": case.outcomes,
            "findings": [{"id": f["tool_call_id"], "tool": f["tool"], "data": f["data"]} for f in case.findings],
            "notes": case.notes,
        }
        if extra:
            summary.update(extra)
        try:
            memo, reply = agents.run_json(self.model, agents.SCRIBE_SYSTEM,
                                          agents.scribe_prompt(summary), agents.SCRIBE_SCHEMA,
                                          agents.validate_scribe, max_tokens=900)
            self._record_model(trace, "scribe", reply)
        except (ModelError, agents.ValidationError) as exc:
            trace.add("guardrail", stage="scribe", action="fallback", detail=str(exc))
            memo = {
                "title": case.alert.get("title", case.case_id),
                "summary": summary["hypothesis"] or "Case closed without a model-written handover.",
                "impact": "unknown",
                "timeline": [f"{f['tool']} -> {str(f['data'])[:80]}" for f in case.findings][:8],
                "next_steps": ["Review this case manually: the handover fell back to the template."],
                "resolution": summary["actions"][0] if summary["actions"] else "none",
            }
        trace.add("memo", **{k: memo[k] for k in ("title", "summary", "impact", "resolution")})
        return memo

    def _finish(self, trace: Trace, case: Case, action_class: str) -> None:
        trace.add("case_end", phase=case.phase.value, action_class=action_class, summary=trace.summary())

    def _result(self, case: Case, trace: Trace, started: float, action_class: str,
                memo: Optional[dict] = None) -> CaseResult:
        return CaseResult(
            case_id=case.case_id, phase=case.phase.value, action_class=action_class,
            oks=case.phase in (Phase.CLOSED, Phase.SILENCED),
            hypothesis=(case.hypothesis or {}).get("hypothesis", ""),
            confidence=(case.hypothesis or {}).get("confidence", 0.0),
            approvals=case.approvals, outcomes=case.outcomes, memo=memo or {},
            tokens=self.tokens, model_calls=self.calls,
            tool_calls=len(trace.of_kind("tool")), elapsed_s=round(time.monotonic() - started, 2),
            trace=trace.events)

    def _degrade(self, case: Case, trace: Trace, started: float, tools: ToolRegistry,
                 reason: str) -> CaseResult:
        trace.add("degraded", reason=reason)
        try:
            if case.phase in (Phase.NEW, Phase.TRIAGED, Phase.INVESTIGATING, Phase.DIAGNOSED,
                              Phase.AWAITING_APPROVAL):
                case.move(Phase.DEGRADED)
        except TransitionError:
            pass
        memo = {
            "title": case.alert.get("title", case.case_id),
            "summary": f"Automated handling stopped: {reason}. A human should take this case.",
            "impact": "unknown — investigation did not finish",
            "timeline": [f"{f['tool']} -> {str(f['data'])[:80]}" for f in case.findings][:8],
            "next_steps": ["Take over the case", "Check the alert's service dashboard"],
            "resolution": "degraded",
        }
        trace.add("memo", **{k: memo[k] for k in ("title", "summary", "impact", "resolution")})
        self._finish(trace, case, "escalate")
        result = self._result(case, trace, started, "escalate", memo=memo)
        result.degraded_reason = reason
        return result

    def _escalate(self, case: Case, trace: Trace, started: float, tools: ToolRegistry,
                  reason: str) -> CaseResult:
        try:
            case.move(Phase.ESCALATED)
        except TransitionError:
            pass
        tools.call("escalate", {"team": "platform-oncall", "reason": reason})
        trace.add("escalation", team="platform-oncall", reason=reason)
        memo = {
            "title": case.alert.get("title", case.case_id),
            "summary": "Escalated to platform-oncall: " + reason,
            "impact": "unknown",
            "timeline": [f"{f['tool']} -> {str(f['data'])[:80]}" for f in case.findings][:8],
            "next_steps": ["Human triage"],
            "resolution": "escalated",
        }
        trace.add("memo", **{k: memo[k] for k in ("title", "summary", "impact", "resolution")})
        self._finish(trace, case, "escalate")
        return self._result(case, trace, started, "escalate", memo=memo)
