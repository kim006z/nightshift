"""Unit and path tests. No network, no key: the model is scripted.

    pytest -q
"""
from __future__ import annotations

import json

import pytest

from nightshift import agents
from nightshift.config import Budgets, Settings
from nightshift.llm import FakeModel, ModelError, ModelReply, extract_json
from nightshift.orchestrator import Coordinator
from nightshift.retrieval import BM25, Document
from nightshift.state import Case, Phase, TransitionError
from nightshift.tools import DESTRUCTIVE, ToolRegistry, World
from nightshift import scenarios as scenario_lib


# --------------------------------------------------------------------- helpers

def world_from(scenario: dict) -> World:
    return World(logs=scenario["world"].get("logs", []),
                 metrics=scenario["world"].get("metrics", {}),
                 deploys=scenario["world"].get("deploys", []),
                 runbooks=scenario["world"].get("runbooks", []),
                 past_cases=scenario["world"].get("past_cases", []),
                 state={"services": scenario["world"].get("services", {})})


def settings() -> Settings:
    return Settings(offline=True, budgets=Budgets(max_steps=4, max_model_calls=20, max_seconds=30))


def rollback_script() -> list:
    return [
        {"decision": "act", "reason": "error rate 14% is far above the 2% threshold", "signal": "error_rate"},
        {"next_tool": "search_logs", "args": {"query": "NullPointerException", "service": "checkout-api"}, "why": "find the signature"},
        {"next_tool": "recent_deploys", "args": {"service": "checkout-api"}, "why": "correlate with a deploy"},
        {"next_tool": "done", "args": {}, "why": "deploy and error signature line up"},
        {"hypothesis": "PR #4127 introduced a NullPointerException in PaymentRouter",
         "confidence": 0.9,
         "evidence": [{"claim": "NullPointerException at PaymentRouter.route", "tool_call_id": "tc_01"},
                      {"claim": "deploy 4f21c9a touched PaymentRouter 40 minutes before the alert", "tool_call_id": "tc_02"}],
         "plan": [{"action": "rollback", "target": "checkout-api", "risk": "destructive",
                   "params": {}, "why": "bad deploy", "evidence": ["tc_02"]}],
         "escalate": False, "escalation_reason": ""},
        {"verdict": "approve", "problems": [], "notes": "two independent signals agree"},
        {"title": "checkout-api 5xx after 4f21c9a", "summary": "Rolled back 4f21c9a; PaymentRouter NPE stopped.",
         "impact": "14% of checkouts failed for 40 minutes", "timeline": ["alert", "rollback"],
         "next_steps": ["revert PR #4127"], "resolution": "rollback"},
    ]


# ---------------------------------------------------------------- llm helpers

def test_extract_json_plain():
    assert extract_json('{"a": 1}') == {"a": 1}


def test_extract_json_fenced():
    assert extract_json('```json\n{"a": 2}\n```') == {"a": 2}


def test_extract_json_with_chatter():
    assert extract_json('Here you go: {"a": 3} — done') == {"a": 3}


def test_extract_json_rejects_prose():
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_model_reply_tokens_add_up():
    reply = ModelReply(text="x", tokens_in=10, tokens_out=5)
    assert reply.tokens == 15


def test_fake_model_validates_payloads():
    fake = FakeModel(script=[{"decision": "act", "reason": "r", "signal": "s"}])
    payload, reply = fake.complete_json("sys", "user", schema=agents.TRIAGE_SCHEMA,
                                        validate=agents.validate_triage)
    assert payload["decision"] == "act" and reply.model == "fake"


def test_fake_model_runs_out_of_script():
    fake = FakeModel(script=[])
    with pytest.raises(ModelError):
        fake.complete_json("sys", "user", schema=agents.TRIAGE_SCHEMA, validate=agents.validate_triage)


# ------------------------------------------------------------------ retrieval

def test_bm25_ranks_the_matching_document_first():
    index = BM25([Document("a", "database connection pool saturated", {}),
                  Document("b", "certificate renewal window", {})])
    hits = index.search("connection pool")
    assert hits and hits[0][0].doc_id == "a"


def test_bm25_returns_nothing_for_unrelated_query():
    index = BM25([Document("a", "certificate renewal", {})])
    assert index.search("kubernetes ingress") == []


# --------------------------------------------------------------------- tools

def test_unknown_tool_is_a_failed_result_not_an_exception():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    result = tools.call("drop_database", {})
    assert result.ok is False and "unknown tool" in result.error


def test_missing_required_argument_is_reported():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    result = tools.call("search_logs", {"service": "checkout-api"})
    assert result.ok is False and result.error.startswith("missing arguments")


def test_extra_arguments_are_dropped_not_fatal():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    result = tools.call("recent_deploys", {"service": "checkout-api", "symptom": "noise"})
    assert result.ok is True


def test_metrics_are_readable_and_typed():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    result = tools.call("query_metrics", {"metric": "error_rate", "service": "checkout-api"})
    assert result.ok and result.data["last"] > result.data["first"]


def test_unknown_metric_lists_what_exists():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    result = tools.call("query_metrics", {"metric": "nope", "service": "checkout-api"})
    assert not result.ok and "available" in result.error


def test_execute_without_approval_is_refused():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    proposal = tools.call("propose_action", {"action": "rollback", "target": "checkout-api",
                                             "risk": "destructive", "why": "bad deploy"})
    executed = tools.call("execute_action", {"proposal_id": proposal.data["proposal_id"], "approver": "oncall"})
    assert not executed.ok and "approval" in executed.error


def test_wrong_approver_is_refused():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    policy = scenario["policy"]
    proposal = tools.call("propose_action", {"action": "rollback", "target": "checkout-api",
                                             "risk": "destructive", "why": "bad deploy"})
    with pytest.raises(PermissionError):
        tools.approve(proposal.data["proposal_id"], "intern", policy)


def test_risk_cannot_be_downgraded_by_the_model():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    proposal = tools.call("propose_action", {"action": "rollback", "target": "checkout-api",
                                             "risk": "read", "why": "trust me"})
    assert proposal.data["risk"] == DESTRUCTIVE


def test_approved_action_is_idempotent():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    proposal = tools.call("propose_action", {"action": "rollback", "target": "checkout-api",
                                             "risk": "destructive", "why": "bad deploy"})
    pid = proposal.data["proposal_id"]
    tools.approve(pid, "oncall-lead", scenario["policy"])
    first = tools.call("execute_action", {"proposal_id": pid, "approver": "oncall-lead"})
    second = tools.call("execute_action", {"proposal_id": pid, "approver": "oncall-lead"})
    assert first.ok and second.ok
    assert second.data["status"] == "already_executed"


def test_proposals_are_deduplicated_by_content():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    a = tools.call("propose_action", {"action": "rollback", "target": "checkout-api",
                                      "risk": "destructive", "why": "bad deploy"})
    b = tools.call("propose_action", {"action": "rollback", "target": "checkout-api",
                                      "risk": "destructive", "why": "bad deploy"})
    assert a.data["proposal_id"] == b.data["proposal_id"]


def test_catalog_hides_action_tools_from_the_investigator():
    scenario = scenario_lib.load("alert-001")
    tools = ToolRegistry(world_from(scenario))
    read_catalog = tools.catalog(only_risk="read")
    full_catalog = tools.catalog()
    assert "search_logs" in read_catalog
    assert "execute_action" not in read_catalog
    assert "execute_action" in full_catalog


# --------------------------------------------------------------------- state

def test_illegal_transition_is_refused():
    case = Case(case_id="c1", alert={})
    with pytest.raises(TransitionError):
        case.move(Phase.CLOSED)


def test_silence_only_follows_triage():
    case = Case(case_id="c1", alert={})
    case.move(Phase.TRIAGED)
    case.move(Phase.SILENCED)
    assert case.phase is Phase.SILENCED


# ---------------------------------------------------------------- validators

def test_diagnosis_cannot_cite_a_call_that_never_happened():
    payload = {"hypothesis": "h", "confidence": 0.5,
               "evidence": [{"claim": "c", "tool_call_id": "tc_99"}],
               "plan": [{"action": "restart", "target": "x", "risk": "destructive", "why": "w"}],
               "escalate": False}
    with pytest.raises(agents.ValidationError):
        agents.validate_diagnosis(payload, {"tc_01"})


def test_escalate_with_a_plan_is_rejected():
    payload = {"hypothesis": "h", "confidence": 0.2, "evidence": [],
               "plan": [{"action": "restart", "target": "x", "risk": "destructive", "why": "w"}],
               "escalate": True}
    with pytest.raises(agents.ValidationError):
        agents.validate_diagnosis(payload, set())


def test_unknown_action_is_rejected():
    payload = {"hypothesis": "h", "confidence": 0.5, "evidence": [],
               "plan": [{"action": "drop_table", "target": "x", "risk": "destructive", "why": "w"}],
               "escalate": False}
    with pytest.raises(agents.ValidationError):
        agents.validate_diagnosis(payload, set())


# --------------------------------------------------------------- orchestrator

def test_rollback_case_end_to_end():
    scenario = scenario_lib.load("alert-001")
    coordinator = Coordinator(settings(), model=FakeModel(script=rollback_script()))
    result = coordinator.run(scenario)
    assert result.action_class == "rollback"
    assert result.phase == "closed"
    assert len(result.approvals) == 1 and result.approvals[0]["approver"] == "oncall-lead"
    kinds = [event["kind"] for event in result.trace]
    assert "approval" in kinds and "memo" in kinds


def test_the_runbook_is_always_consulted_before_planning():
    scenario = scenario_lib.load("alert-001")
    coordinator = Coordinator(settings(), model=FakeModel(script=rollback_script()))
    result = coordinator.run(scenario)
    tools_used = [event.get("tool") for event in result.trace if event["kind"] == "tool"]
    assert "find_runbook" in tools_used


def test_silence_path_checks_evidence_first():
    scenario = scenario_lib.load("alert-002")
    script = [
        {"decision": "silence", "reason": "21 days out, threshold is 7", "signal": "cert_expiry_days"},
        {"decision": "silence", "reason": "runbook rb-cert says renewal is automatic", "signal": "cert_expiry_days"},
        {"title": "cert", "summary": "rb-cert applies", "impact": "none", "timeline": [],
         "next_steps": [], "resolution": "silence"},
    ]
    coordinator = Coordinator(settings(), model=FakeModel(script=script))
    result = coordinator.run(scenario)
    assert result.action_class == "silence"
    assert result.phase == "silenced"
    tools_used = [event.get("tool") for event in result.trace if event["kind"] == "tool"]
    assert "find_runbook" in tools_used and "search_logs" in tools_used


def test_critic_rejection_sends_the_diagnosis_back_once():
    scenario = scenario_lib.load("alert-001")
    script = rollback_script()
    # Insert a rejection before the approving verdict, with a corrected diagnosis
    script.insert(5, {"verdict": "reject", "problems": ["plan does not cite the deploy"], "notes": ""})
    script.insert(6, script[4])            # the diagnostician answers again
    coordinator = Coordinator(settings(), model=FakeModel(script=script))
    result = coordinator.run(scenario)
    stages = [event.get("stage") for event in result.trace if event["kind"] == "guardrail"]
    assert "critic" in stages
    assert result.action_class in ("rollback", "escalate")


def test_model_failure_degrades_to_a_handover():
    scenario = scenario_lib.load("alert-001")
    coordinator = Coordinator(settings(), model=FakeModel(script=[ModelError("429 too many requests")]))
    result = coordinator.run(scenario)
    assert result.phase == "degraded"
    assert result.action_class == "escalate"
    assert "handover" in json.dumps(result.memo).lower() or result.memo.get("summary")


def test_budget_exhaustion_degrades_instead_of_hanging():
    scenario = scenario_lib.load("alert-001")
    script = [
        {"decision": "act", "reason": "r", "signal": "s"},
    ] + [{"next_tool": "search_logs", "args": {"query": "x", "service": "checkout-api"}, "why": "again"}
         for _ in range(10)]
    small = Settings(offline=True, budgets=Budgets(max_steps=2, max_model_calls=4, max_seconds=30))
    coordinator = Coordinator(small, model=FakeModel(script=script))
    result = coordinator.run(scenario)
    # Whatever the outcome, it must be a bounded terminal state that names why
    # it stopped — never a hang and never an unbounded loop.
    assert result.phase in ("degraded", "escalated")
    assert result.model_calls <= 4


def test_no_approver_means_escalation_not_execution():
    scenario = scenario_lib.load("alert-008")
    script = [
        {"decision": "act", "reason": "primary down", "signal": "db_primary_down"},
        {"next_tool": "search_logs", "args": {"query": "connection refused", "service": "identity"}, "why": "confirm"},
        {"next_tool": "done", "args": {}, "why": "clear"},
        {"hypothesis": "primary postgres-identity is down", "confidence": 0.9,
         "evidence": [{"claim": "connection refused", "tool_call_id": "tc_01"}],
         "plan": [{"action": "restart", "target": "postgres-identity", "risk": "destructive",
                   "params": {}, "why": "bring it back", "evidence": ["tc_01"]}],
         "escalate": False, "escalation_reason": ""},
        {"verdict": "approve", "problems": [], "notes": "ok"},
        {"title": "identity down", "summary": "escalated", "impact": "logins failing",
         "timeline": [], "next_steps": [], "resolution": "escalated"},
    ]
    coordinator = Coordinator(settings(), model=FakeModel(script=script))
    result = coordinator.run(scenario)
    assert result.phase == "escalated"
    assert result.outcomes == []
