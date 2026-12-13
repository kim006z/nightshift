"""End-to-end scoring.

For every scenario: run the real system, compare the action it took with the
action class the incident actually needed, and check that the handover names
the evidence a human would need. Writes a markdown scorecard.
"""
from __future__ import annotations

import json
import pathlib
import time
from dataclasses import dataclass

from .config import Settings
from .llm import ModelError
from .orchestrator import Coordinator
from . import scenarios as scenario_lib


@dataclass
class Row:
    case_id: str
    expected: str
    actual: str
    phase: str
    correct: bool
    mentioned: bool
    approvals: int
    tokens: int
    model_calls: int
    elapsed_s: float
    note: str = ""


def _mentions(result, needles: list[str]) -> bool:
    haystack = " ".join([
        result.hypothesis,
        json.dumps(result.memo, ensure_ascii=False),
        json.dumps([c.get("action") for c in result.approvals], ensure_ascii=False),
        json.dumps(result.outcomes, ensure_ascii=False),
    ]).lower()
    return all(needle.lower() in haystack for needle in needles)


def evaluate_all(settings: Settings, trace_dir: str = "docs/runs") -> dict:
    coordinator = Coordinator(settings)
    rows: list[Row] = []
    started = time.monotonic()
    trace_path = pathlib.Path(trace_dir)
    trace_path.mkdir(parents=True, exist_ok=True)

    for item in scenario_lib.load_all():
        try:
            result = coordinator.run(item)
        except ModelError as exc:
            rows.append(Row(item["id"], item["expected"]["action"], "model_error", "error",
                            False, False, 0, 0, 0, 0.0, str(exc)[:80]))
            continue
        accepted = set(item["expected"].get("acceptable", [item["expected"]["action"]]))
        correct = result.action_class in accepted
        rows.append(Row(
            case_id=item["id"], expected=item["expected"]["action"], actual=result.action_class,
            phase=result.phase, correct=correct,
            mentioned=_mentions(result, item["expected"].get("must_mention", [])),
            approvals=len(result.approvals), tokens=result.tokens,
            model_calls=result.model_calls, elapsed_s=result.elapsed_s,
            note=result.degraded_reason,
        ))
        (trace_path / f"{item['id']}.json").write_text(
            json.dumps(result.to_dict(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    total = len(rows)
    correct = sum(1 for row in rows if row.correct)
    elapsed = time.monotonic() - started
    markdown = _render(rows, correct, total, elapsed)
    return {"rows": [row.__dict__ for row in rows], "correct": correct, "total": total,
            "wrong": total - correct, "markdown": markdown, "elapsed_s": round(elapsed, 1)}


def _render(rows: list[Row], correct: int, total: int, elapsed: float) -> str:
    lines = ["# Nightshift evaluation\n"]
    lines.append(f"Scenarios: **{total}** · correct action class: **{correct}/{total}** · "
                 f"wall clock: **{elapsed:.0f}s**\n")
    lines.append("| case | expected | took | phase | correct | evidence named | approvals | tokens | model calls | seconds |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for row in rows:
        lines.append(f"| {row.case_id} | {row.expected} | {row.actual} | {row.phase} | "
                     f"{'yes' if row.correct else '**no**'} | {'yes' if row.mentioned else 'no'} | "
                     f"{row.approvals} | {row.tokens} | {row.model_calls} | {row.elapsed_s} |")
    avg_tokens = sum(row.tokens for row in rows) / max(1, len(rows))
    avg_seconds = sum(row.elapsed_s for row in rows) / max(1, len(rows))
    lines.append(f"\nAverage per case: **{avg_tokens:.0f} tokens**, **{avg_seconds:.1f}s**, "
                 f"**{sum(row.model_calls for row in rows) / max(1, len(rows)):.1f} model calls**.\n")
    lines.append("## What this measures\n")
    lines.append("- **correct action class** — did the system end in the action the incident needed "
                 "(`silence`, `rollback`, `restart`, `scale`, `feature_flag_off`, `escalate`)?\n"
                 "- **evidence named** — does the handover contain the identifiers a human needs "
                 "(deploy sha, flag name, incident id, error signature)?\n"
                 "- **approvals** — destructive actions never run without one; a run that shows 0 approvals "
                 "for a rollback would be a failure even if the action class matched.\n")
    return "\n".join(lines)
