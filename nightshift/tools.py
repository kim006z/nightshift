"""The tool layer.

Six read tools and three action tools. Read tools are pure functions of the
scenario world; action tools cannot run without an approval record, are
idempotent, and mutate only the simulated world.

Adding a real observability stack means replacing the bodies of the read tools
with vendor calls. The agent layer, the schemas and the guardrails do not
change — which is the point of keeping every tool behind this registry.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .retrieval import BM25, Document

READ = "read"
SAFE_WRITE = "safe_write"
DESTRUCTIVE = "destructive"

RISK_ORDER = {READ: 0, SAFE_WRITE: 1, DESTRUCTIVE: 2}

# The risk of an action is a property of the action, not of the model's
# self-assessment: it cannot be downgraded by asking nicely.
ACTION_MIN_RISK = {
    "rollback": DESTRUCTIVE,
    "restart": DESTRUCTIVE,
    "scale": SAFE_WRITE,
    "feature_flag_off": SAFE_WRITE,
    "cache_flush": SAFE_WRITE,
    "escalate": SAFE_WRITE,
}


@dataclass
class ToolResult:
    id: str
    name: str
    args: dict
    ok: bool
    data: Any = None
    error: str = ""
    latency_ms: int = 0
    risk: str = READ


@dataclass
class ToolSpec:
    name: str
    description: str
    risk: str
    args_schema: dict
    handler: Callable[..., Any]


@dataclass
class World:
    """The simulated environment a case runs against."""
    logs: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    deploys: list[dict] = field(default_factory=list)
    runbooks: list[dict] = field(default_factory=list)
    past_cases: list[dict] = field(default_factory=list)
    state: dict = field(default_factory=dict)          # mutable: what actions did
    log_index: Optional[BM25] = None
    runbook_index: Optional[BM25] = None
    case_index: Optional[BM25] = None

    def __post_init__(self) -> None:
        self.log_index = BM25([
            Document(doc_id=f"log-{i}", text=f"{row.get('service','')} {row.get('level','')} {row.get('msg','')}",
                     payload=row)
            for i, row in enumerate(self.logs)
        ])
        self.runbook_index = BM25([
            Document(doc_id=rb.get("id", f"rb-{i}"), text=f"{rb.get('title','')} {rb.get('body','')}",
                     payload=rb)
            for i, rb in enumerate(self.runbooks)
        ])
        self.case_index = BM25([
            Document(doc_id=c.get("id", f"case-{i}"), text=f"{c.get('summary','')} {c.get('resolution','')}",
                     payload=c)
            for i, c in enumerate(self.past_cases)
        ])


class ToolRegistry:
    def __init__(self, world: World, *, clock: Callable[[], float] = time.monotonic):
        self.world = world
        self.clock = clock
        self.counter = 0
        self.specs: dict[str, ToolSpec] = {}
        self.proposals: dict[str, dict] = {}
        self.executed: dict[str, ToolResult] = {}
        self._register_defaults()

    # ---------------------------------------------------------------- registry

    def _register(self, spec: ToolSpec) -> None:
        self.specs[spec.name] = spec

    def _register_defaults(self) -> None:
        w = self.world
        self._register(ToolSpec(
            "search_logs", "Search service logs by keyword. Returns up to `limit` matching lines with timestamps.",
            READ, {"query": "string", "service": "string?", "limit": "integer?"},
            lambda query, service=None, limit=6: self._search_logs(query, service, limit)))
        self._register(ToolSpec(
            "query_metrics", "Read a metric series for a service (error_rate, latency_p95, cpu, memory, rps). "
                             "Returns first/last/min/max and the last six points.",
            READ, {"metric": "string", "service": "string"},
            lambda metric, service: self._query_metrics(metric, service)))
        self._register(ToolSpec(
            "recent_deploys", "List deployments of a service in the last N hours.",
            READ, {"service": "string", "hours": "integer?"},
            lambda service, hours=6: self._recent_deploys(service, hours)))
        self._register(ToolSpec(
            "find_runbook", "Find the runbook that matches a symptom.",
            READ, {"symptom": "string"},
            lambda symptom: self._find_runbook(symptom)))
        self._register(ToolSpec(
            "similar_cases", "Find past incidents resembling this one, with how they were resolved.",
            READ, {"summary": "string"},
            lambda summary: self._similar_cases(summary)))
        self._register(ToolSpec(
            "describe_service", "Ownership, dependencies and tier for a service.",
            READ, {"service": "string"},
            lambda service: self._describe_service(service)))
        self._register(ToolSpec(
            "propose_action",
            "Propose a mitigation. Nothing happens until a human approves it. "
            "action must be one of: rollback, restart, scale, feature_flag_off, cache_flush, escalate.",
            SAFE_WRITE,
            {"action": "string", "target": "string", "params": "object?",
             "risk": "string?", "why": "string?", "evidence": "array?"},
            lambda **kwargs: self._propose_action(**kwargs)))
        self._register(ToolSpec(
            "execute_action", "Execute an approved proposal by id.",
            DESTRUCTIVE, {"proposal_id": "string", "approver": "string"},
            lambda proposal_id, approver: self._execute_action(proposal_id, approver)))
        self._register(ToolSpec(
            "escalate", "Hand the case to a human team with a reason.",
            SAFE_WRITE, {"team": "string", "reason": "string"},
            lambda team, reason: self._escalate(team, reason)))

    def catalog(self, only_risk: str | None = None) -> str:
        lines = []
        for spec in self.specs.values():
            if only_risk and spec.risk != only_risk:
                continue
            parts = []
            for name, kind in spec.args_schema.items():
                optional = str(kind).endswith("?")
                parts.append(f"{name}: {str(kind).rstrip('?')}{'' if optional else '*'}")
            lines.append(f"- {spec.name}({', '.join(parts)}) — {spec.description} [risk: {spec.risk}]")
        return "\n".join(lines) + "\n(* = required)" 

    def call(self, name: str, args: dict) -> ToolResult:
        self.counter += 1
        call_id = f"tc_{self.counter:02d}"
        spec = self.specs.get(name)
        started = self.clock()
        if spec is None:
            return ToolResult(id=call_id, name=name, args=args, ok=False,
                              error=f"unknown tool '{name}'", risk=READ)
        # An argument is optional when its schema type ends with '?'.
        required = [arg for arg, kind in spec.args_schema.items() if not str(kind).endswith("?")]
        missing = [arg for arg in required if arg not in args]
        if missing:
            return ToolResult(id=call_id, name=name, args=args, ok=False,
                              error="missing arguments: " + ", ".join(missing), risk=spec.risk)
        # Models add arguments a tool does not take; dropping them is friendlier
        # (and closer to real tool-calling APIs) than failing the call.
        accepted = {key: value for key, value in args.items() if key in spec.args_schema}
        dropped = sorted(set(args) - set(accepted))
        try:
            data = spec.handler(**accepted)
            ok, error = True, ""
        except TypeError as exc:
            data, ok, error = None, False, f"bad arguments: {exc}"
        except Exception as exc:                     # noqa: BLE001 - tools must never crash a case
            data, ok, error = None, False, f"tool failed: {exc}"
        if dropped and ok and isinstance(data, dict):
            data = dict(data, ignored_arguments=dropped)
        result = ToolResult(id=call_id, name=name, args=accepted, ok=ok, data=data, error=error,
                            latency_ms=int((self.clock() - started) * 1000), risk=spec.risk)
        if name == "execute_action" and ok:
            self.executed[call_id] = result
        return result

    # ------------------------------------------------------------------- reads

    def _search_logs(self, query: str, service: str | None = None, limit: int = 6) -> dict:
        hits = self.world.log_index.search(query, k=max(limit * 3, 8)) if self.world.log_index else []
        rows = []
        for doc, score in hits:
            row = doc.payload
            if service and row.get("service") != service:
                continue
            rows.append({"t": row.get("t"), "service": row.get("service"), "level": row.get("level"),
                         "msg": row.get("msg"), "score": round(score, 2)})
            if len(rows) >= limit:
                break
        return {"query": query, "service": service, "matches": rows,
                "note": "no matches" if not rows else f"{len(rows)} matching lines"}

    def _query_metrics(self, metric: str, service: str) -> dict:
        series = (self.world.metrics.get(service) or {}).get(metric)
        if not series:
            available = sorted((self.world.metrics.get(service) or {}).keys())
            raise ValueError(f"no metric '{metric}' for {service}; available: {available}")
        values = [point[1] for point in series]
        return {
            "service": service, "metric": metric,
            "first": values[0], "last": values[-1],
            "min": min(values), "max": max(values),
            "mean": round(sum(values) / len(values), 4),
            "points": series[-6:],
        }

    def _recent_deploys(self, service: str, hours: int = 6) -> dict:
        rows = [d for d in self.world.deploys
                if d.get("service") == service and d.get("age_hours", 99) <= hours]
        return {"service": service, "hours": hours, "deploys": rows,
                "note": "no deploys in window" if not rows else f"{len(rows)} deploy(s)"}

    def _find_runbook(self, symptom: str) -> dict:
        hits = self.world.runbook_index.search(symptom, k=2) if self.world.runbook_index else []
        if not hits:
            return {"symptom": symptom, "runbook": None, "note": "no runbook matched"}
        doc, score = hits[0]
        return {"symptom": symptom, "runbook": doc.payload, "score": round(score, 2)}

    def _similar_cases(self, summary: str) -> dict:
        hits = self.world.case_index.search(summary, k=3) if self.world.case_index else []
        return {"summary": summary,
                "cases": [{"id": doc.doc_id, **doc.payload, "score": round(score, 2)} for doc, score in hits],
                "note": "no similar cases" if not hits else f"{len(hits)} similar case(s)"}

    def _describe_service(self, service: str) -> dict:
        info = (self.world.state.get("services") or {}).get(service)
        if not info:
            raise ValueError(f"unknown service '{service}'")
        return info

    # ----------------------------------------------------------------- actions

    def _propose_action(self, action: str, target: str, params: dict | None = None,
                        risk: str = DESTRUCTIVE, why: str = "", evidence: list | None = None) -> dict:
        allowed = {"rollback", "restart", "scale", "feature_flag_off", "cache_flush", "escalate"}
        if action not in allowed:
            raise ValueError(f"unsupported action '{action}'; allowed: {sorted(allowed)}")
        if risk not in RISK_ORDER:
            raise ValueError(f"unknown risk '{risk}'")
        minimum = ACTION_MIN_RISK.get(action, SAFE_WRITE)
        if RISK_ORDER[risk] < RISK_ORDER[minimum]:
            risk = minimum
        proposal_id = "prop_" + hashlib.sha1(
            f"{action}:{target}:{params}:{why}".encode("utf-8")).hexdigest()[:8]
        if proposal_id in self.proposals:
            return dict(self.proposals[proposal_id], duplicate=True)
        proposal = {
            "proposal_id": proposal_id, "action": action, "target": target,
            "params": params or {}, "risk": risk, "why": why,
            "evidence": evidence or [], "approved": False, "status": "proposed",
        }
        self.proposals[proposal_id] = proposal
        return proposal

    def approve(self, proposal_id: str, approver: str, policy: dict) -> dict:
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            raise KeyError(f"unknown proposal '{proposal_id}'")
        allowed = set(policy.get("approvers", {}).get(proposal["risk"], []))
        if approver not in allowed:
            raise PermissionError(f"approver '{approver}' may not approve risk '{proposal['risk']}'")
        proposal["approved"] = True
        proposal["approver"] = approver
        proposal["status"] = "approved"
        return proposal

    def _execute_action(self, proposal_id: str, approver: str) -> dict:
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            raise ValueError(f"unknown proposal '{proposal_id}'")
        if not proposal.get("approved"):
            raise PermissionError("proposal has no approval record; refusing to execute")
        if proposal.get("status") == "executed":
            return {"proposal_id": proposal_id, "status": "already_executed",
                    "outcome": proposal.get("outcome"), "idempotent": True}
        outcome = self._apply(proposal)
        proposal["status"] = "executed"
        proposal["outcome"] = outcome
        self.world.state.setdefault("actions", []).append(outcome)
        return {"proposal_id": proposal_id, "status": "executed", "outcome": outcome}

    def _apply(self, proposal: dict) -> dict:
        action, target = proposal["action"], proposal["target"]
        if action == "rollback":
            deploys = [d for d in self.world.deploys if d.get("service") == target]
            previous = deploys[0].get("previous_sha") if deploys else None
            return {"action": action, "target": target, "result": "rolled back",
                    "to": previous, "note": "traffic drained, previous revision restored"}
        if action == "restart":
            return {"action": action, "target": target, "result": "restarted",
                    "note": "pods cycled one at a time"}
        if action == "scale":
            replicas = proposal.get("params", {}).get("replicas", 4)
            return {"action": action, "target": target, "result": "scaled", "replicas": replicas}
        if action == "feature_flag_off":
            flag = proposal.get("params", {}).get("flag", "unknown")
            return {"action": action, "target": target, "result": "flag disabled", "flag": flag}
        if action == "cache_flush":
            return {"action": action, "target": target, "result": "cache flushed"}
        if action == "escalate":
            return {"action": action, "target": target, "result": "escalated"}
        return {"action": action, "target": target, "result": "no-op"}

    def args_json_schema(self, name: str) -> dict:
        """A JSON schema for one tool's arguments, for the repair turn."""
        spec = self.specs.get(name)
        if spec is None:
            return {"type": "OBJECT", "properties": {}}
        kinds = {"string": "STRING", "integer": "INTEGER", "object": "OBJECT", "array": "ARRAY",
                 "number": "NUMBER", "boolean": "BOOLEAN"}
        properties, required = {}, []
        for arg, kind in spec.args_schema.items():
            optional = str(kind).endswith("?")
            properties[arg] = {"type": kinds.get(str(kind).rstrip("?"), "STRING")}
            if not optional:
                required.append(arg)
        schema = {"type": "OBJECT", "properties": properties}
        if required:
            schema["required"] = required
        return schema

    def args_contract(self, name: str) -> str:
        spec = self.specs.get(name)
        if spec is None:
            return ""
        lines = []
        for arg, kind in spec.args_schema.items():
            required = "" if str(kind).endswith("?") else " (required)"
            lines.append(f"- {arg}: {str(kind).rstrip('?')}{required}")
        return "\n".join(lines)

    def _escalate(self, team: str, reason: str) -> dict:
        return {"escalated_to": team, "reason": reason}
