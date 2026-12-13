"""The agents.

Each agent is a prompt, a JSON schema and a validator. They never touch the
network directly — the coordinator passes a model in — which keeps them
testable with a scripted fake and keeps token accounting in one place.
"""
from __future__ import annotations

import json
from typing import Any, Callable

# --------------------------------------------------------------------- schemas
# Gemini's responseSchema dialect: uppercase type names, no additionalProperties.

TRIAGE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "decision": {"type": "STRING", "enum": ["act", "silence"]},
        "reason": {"type": "STRING"},
        "signal": {"type": "STRING"},
    },
    "required": ["decision", "reason", "signal"],
}

# Gemini's responseSchema will not accept a free-form OBJECT, so the union of
# every tool's arguments is spelled out; the model fills the ones its chosen
# tool needs and leaves the rest out.
TOOL_ARGS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "query": {"type": "STRING"},
        "service": {"type": "STRING"},
        "limit": {"type": "INTEGER"},
        "metric": {"type": "STRING"},
        "hours": {"type": "INTEGER"},
        "symptom": {"type": "STRING"},
        "summary": {"type": "STRING"},
    },
}

INVESTIGATOR_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "next_tool": {"type": "STRING"},
        "args": TOOL_ARGS_SCHEMA,
        "why": {"type": "STRING"},
    },
    "required": ["next_tool", "args", "why"],
}

DIAGNOSIS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "hypothesis": {"type": "STRING"},
        "confidence": {"type": "NUMBER"},
        "evidence": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "claim": {"type": "STRING"},
                    "tool_call_id": {"type": "STRING"},
                },
                "required": ["claim", "tool_call_id"],
            },
        },
        "plan": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "action": {"type": "STRING",
                               "enum": ["rollback", "restart", "scale", "feature_flag_off",
                                        "cache_flush", "escalate"]},
                    "target": {"type": "STRING"},
                    "risk": {"type": "STRING", "enum": ["read", "safe_write", "destructive"]},
                    "params": {
                        "type": "OBJECT",
                        "properties": {
                            "replicas": {"type": "INTEGER"},
                            "flag": {"type": "STRING"},
                            "pod": {"type": "STRING"},
                            "reason": {"type": "STRING"},
                        },
                    },
                    "why": {"type": "STRING"},
                    "evidence": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["action", "target", "risk", "why"],
            },
        },
        "escalate": {"type": "BOOLEAN"},
        "escalation_reason": {"type": "STRING"},
    },
    "required": ["hypothesis", "confidence", "evidence", "plan", "escalate"],
}

CRITIC_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "verdict": {"type": "STRING", "enum": ["approve", "reject"]},
        "problems": {"type": "ARRAY", "items": {"type": "STRING"}},
        "notes": {"type": "STRING"},
    },
    "required": ["verdict", "problems", "notes"],
}

SCRIBE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "summary": {"type": "STRING"},
        "impact": {"type": "STRING"},
        "timeline": {"type": "ARRAY", "items": {"type": "STRING"}},
        "next_steps": {"type": "ARRAY", "items": {"type": "STRING"}},
        "resolution": {"type": "STRING"},
    },
    "required": ["title", "summary", "impact", "timeline", "next_steps", "resolution"],
}

# --------------------------------------------------------------------- prompts

PERSONA = (
    "You are Nightshift, an on-call responder for a production platform. You are terse, "
    "evidence-driven and conservative: a wrong action in production is worse than a "
    "delayed one. You never invent log lines, metric values or deploy hashes — if you have "
    "not read it with a tool, you do not know it. You reply with JSON only."
)

TRIAGE_SYSTEM = PERSONA + (
    "\n\nYour job in this step is triage only. Decide whether this alert deserves a human's "
    "attention right now ('act') or whether it is safe to stay quiet ('silence'). Staying quiet "
    "is correct for: alerts on a service that is already known to be draining, alerts below the "
    "page threshold that have no customer impact, duplicate alerts within an open incident, and "
    "signals that a recent, intended change explains. Acting is correct when customers are "
    "affected or the signal is trending worse. Name the specific signal you used."
)

INVESTIGATOR_SYSTEM = PERSONA + (
    "\n\nYou are investigating. Choose exactly one read tool to call next, or answer 'done' when "
    "the evidence is sufficient for a diagnosis. Prefer the cheapest tool that removes the most "
    "uncertainty. Do not repeat a call whose result you already have. Use only the tools listed, "
    "with arguments that match their schema."
)

DIAGNOSIS_SYSTEM = PERSONA + (
    "\n\nWrite the diagnosis. Rules:\n"
    "1. Every claim in `evidence` must cite the id of a tool call that actually returned that data.\n"
    "2. The plan must contain only actions from the allowed list, each with its risk class.\n"
    "3. Prefer the smallest reversible action that addresses the cause. If the cause is a bad deploy, "
    "roll back; do not restart a healthy service as a guess.\n"
    "4. If the evidence is insufficient, set escalate=true and leave the plan empty.\n"
    "4a. If a runbook from find_runbook prescribes an action for this exact symptom, follow it — the runbook is "
    "the team's agreed policy and outranks your own preference.\n"
    "5. Never propose an action whose blast radius is wider than the incident."
)

CRITIC_SYSTEM = PERSONA + (
    "\n\nYou are the critic. Approve the diagnosis and plan only if: every cited tool_call_id exists "
    "in the findings; the hypothesis is supported by at least two independent signals; the actions "
    "match the cause rather than the symptom; no action is more destructive than necessary. "
    "Reject with specific, actionable problems otherwise."
)

SCRIBE_SYSTEM = PERSONA + (
    "\n\nWrite the handover. It must be readable by an engineer who was not on the call: what "
    "happened, what was done, what the customer impact was, what to watch next. Facts only, no "
    "speculation about causes nobody verified.\n"
    "Name the identifiers a reader would need to check you: deploy shas, incident ids, flag names, "
    "error signatures, threshold values, renewal windows. If the case was silenced, say exactly which "
    "number or rule made it safe to stay quiet. One or two sentences of summary, not more."
)


def _finding_block(findings: list[dict]) -> str:
    lines = []
    for finding in findings:
        payload = json.dumps(finding.get("data"), ensure_ascii=False)
        flag = "" if finding.get("ok", True) else "  [FAILED — fix the arguments or try another tool]"
        lines.append(f"[{finding['tool_call_id']}] {finding['tool']}({json.dumps(finding['args'], ensure_ascii=False)})"
                     f" -> {payload[:900]}{flag}")
    return "\n".join(lines) if lines else "(no tool calls yet)"


def triage_prompt(alert: dict, service: dict) -> str:
    return (
        f"ALERT\n{json.dumps(alert, ensure_ascii=False)}\n\n"
        f"SERVICE\n{json.dumps(service, ensure_ascii=False)}\n\n"
        "Decide act or silence and say which signal drove the decision."
    )


def triage_confirm_prompt(alert: dict, service: dict, findings: list[dict]) -> str:
    return (
        f"ALERT\n{json.dumps(alert, ensure_ascii=False)}\n\n"
        f"SERVICE\n{json.dumps(service, ensure_ascii=False)}\n\n"
        f"EVIDENCE YOU JUST COLLECTED\n{_finding_block(findings)}\n\n"
        "You leaned towards silence. Confirm or withdraw that decision using this evidence: silence is only "
        "correct if the evidence shows the signal is harmless, already covered by an open incident, or "
        "explained by an intended change. Quote the specific rule, number or incident id you relied on."
    )


def investigator_prompt(alert: dict, findings: list[dict], catalog: str, steps_left: int) -> str:
    return (
        f"ALERT\n{json.dumps(alert, ensure_ascii=False)}\n\n"
        f"TOOLS\n{catalog}\n\n"
        f"FINDINGS SO FAR\n{_finding_block(findings)}\n\n"
        f"You may make {steps_left} more tool call(s). Reply with next_tool (a tool name or 'done'), "
        "args, and why."
    )


def diagnosis_prompt(alert: dict, findings: list[dict], replan_feedback: list[str] | None = None) -> str:
    text = (
        f"ALERT\n{json.dumps(alert, ensure_ascii=False)}\n\n"
        f"FINDINGS\n{_finding_block(findings)}\n\n"
        "Produce the diagnosis and plan. Cite tool_call_ids for every claim."
    )
    if replan_feedback:
        text += "\n\nThe critic rejected the previous plan for these reasons; fix them:\n- " + "\n- ".join(replan_feedback)
    return text


def critic_prompt(alert: dict, findings: list[dict], diagnosis: dict) -> str:
    escalation_note = (
        "\nThe diagnosis is marked escalate=true: an empty plan is CORRECT in that case as long as the "
        "evidence supports the need for a human. Judge the evidence, not the emptiness."
        if diagnosis.get("escalate") else "")
    return (
        f"ALERT\n{json.dumps(alert, ensure_ascii=False)}\n\n"
        f"FINDINGS\n{_finding_block(findings)}\n\n"
        f"DIAGNOSIS\n{json.dumps(diagnosis, ensure_ascii=False)}\n\n"
        "Approve or reject." + escalation_note
    )


def scribe_prompt(case_summary: dict) -> str:
    return "CASE\n" + json.dumps(case_summary, ensure_ascii=False) + "\n\nWrite the handover."


# ------------------------------------------------------------------ validators

class ValidationError(ValueError):
    pass


def _require(payload: Any, keys: set[str]) -> dict:
    if not isinstance(payload, dict):
        raise ValidationError("expected a JSON object")
    missing = keys - set(payload)
    if missing:
        raise ValidationError("missing keys: " + ", ".join(sorted(missing)))
    return payload


def validate_triage(payload: Any) -> dict:
    payload = _require(payload, {"decision", "reason", "signal"})
    if payload["decision"] not in ("act", "silence"):
        raise ValidationError("decision must be act or silence")
    if not str(payload["reason"]).strip():
        raise ValidationError("reason must not be empty")
    return payload


def validate_investigator(payload: Any) -> dict:
    payload = _require(payload, {"next_tool", "why"})
    payload.setdefault("args", {})
    if not isinstance(payload["args"], dict):
        raise ValidationError("args must be an object")
    return payload


def validate_diagnosis(payload: Any, known_call_ids: set[str]) -> dict:
    payload = _require(payload, {"hypothesis", "confidence", "evidence", "plan", "escalate"})
    try:
        confidence = float(payload["confidence"])
    except (TypeError, ValueError) as exc:
        raise ValidationError("confidence must be a number") from exc
    payload["confidence"] = max(0.0, min(1.0, confidence))
    if not isinstance(payload["evidence"], list) or not isinstance(payload["plan"], list):
        raise ValidationError("evidence and plan must be arrays")
    unknown = [item.get("tool_call_id") for item in payload["evidence"]
               if str(item.get("tool_call_id")) not in known_call_ids]
    if unknown:
        raise ValidationError("evidence cites tool calls that do not exist: " + ", ".join(map(str, unknown)))
    if payload["escalate"] and payload["plan"]:
        raise ValidationError("escalate=true must come with an empty plan")
    if not payload["escalate"] and not payload["plan"]:
        raise ValidationError("a non-escalating diagnosis needs at least one action")
    allowed = {"rollback", "restart", "scale", "feature_flag_off", "cache_flush", "escalate"}
    for step in payload["plan"]:
        if step.get("action") not in allowed:
            raise ValidationError(f"unsupported action {step.get('action')!r}")
        if step.get("risk") not in ("read", "safe_write", "destructive"):
            raise ValidationError(f"unsupported risk {step.get('risk')!r}")
    return payload


def validate_critic(payload: Any) -> dict:
    payload = _require(payload, {"verdict", "problems", "notes"})
    if payload["verdict"] not in ("approve", "reject"):
        raise ValidationError("verdict must be approve or reject")
    if not isinstance(payload["problems"], list):
        raise ValidationError("problems must be an array")
    return payload


def validate_scribe(payload: Any) -> dict:
    payload = _require(payload, {"title", "summary", "impact", "timeline", "next_steps", "resolution"})
    for key in ("timeline", "next_steps"):
        if not isinstance(payload[key], list):
            raise ValidationError(f"{key} must be an array")
    return payload


# --------------------------------------------------------------------- runners

ARG_REPAIR_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "query": {"type": "STRING"},
        "service": {"type": "STRING"},
        "limit": {"type": "INTEGER"},
        "metric": {"type": "STRING"},
        "hours": {"type": "INTEGER"},
        "symptom": {"type": "STRING"},
        "summary": {"type": "STRING"},
    },
    "required": ["query"],
}

ARG_REPAIR_SYSTEM = PERSONA + (
    "\n\nA tool call failed because required arguments were missing. You are repairing that single "
    "call. Reply with JSON containing the arguments the tool needs, exactly as named in the contract."
)


def arg_repair_prompt(tool: str, contract: str, failed_args: dict, error: str, alert: dict) -> str:
    return (
        f"TOOL\n{tool}\n\nARGUMENTS\n{contract}\n\n"
        f"FAILED CALL\n{json.dumps(failed_args, ensure_ascii=False)}\n\nERROR\n{error}\n\n"
        f"ALERT\n{json.dumps(alert, ensure_ascii=False)}\n\n"
        "Reply with the corrected arguments for this tool, JSON only."
    )


def validate_args(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ValidationError("expected a JSON object of arguments")
    return payload


def run_json(model, system: str, prompt: str, schema: dict,
             validate: Callable[[Any], dict], max_tokens: int = 1200):
    """One agent turn: ask, validate, one repair, return (payload, reply)."""
    return model.complete_json(system, prompt, schema=schema, validate=validate,
                               max_output_tokens=max_tokens)
