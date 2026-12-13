#!/usr/bin/env python3
"""Build the case-room data file from recorded runs.

    python3 tools/make_web.py

Reads docs/runs/*.json (real executions) and writes data/runs.json, which the
static case room renders. Nothing is summarised away: every trace event the
agent produced is in the file, which is why the page can be audited.
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from nightshift import scenarios as scenario_lib  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "docs" / "runs"
OUT = ROOT / "data" / "runs.json"
EVAL = ROOT / "docs" / "eval.md"


def main() -> int:
    cases = []
    for path in sorted(RUNS.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        meta = scenario_lib.load(payload["case_id"])
        expected = meta["expected"]
        cases.append({
            "case_id": payload["case_id"],
            "title": meta["title"],
            "alert": meta["alert"],
            "expected": expected["action"],
            "acceptable": expected.get("acceptable", [expected["action"]]),
            "must_mention": expected.get("must_mention", []),
            "phase": payload["phase"],
            "action_class": payload["action_class"],
            "hypothesis": payload.get("hypothesis", ""),
            "confidence": payload.get("confidence", 0),
            "approvals": payload.get("approvals", []),
            "outcomes": payload.get("outcomes", []),
            "memo": payload.get("memo", {}),
            "tokens": payload.get("tokens", 0),
            "model_calls": payload.get("model_calls", 0),
            "tool_calls": payload.get("tool_calls", 0),
            "elapsed_s": payload.get("elapsed_s", 0),
            "degraded_reason": payload.get("degraded_reason", ""),
            "trace": payload.get("trace", []),
        })
    out = {
        "generated": "2026-12-14",
        "system": {"model_route": ["gemini-3.1-flash-lite", "gemini-flash-lite-latest"],
                   "tests": 32, "scenarios": len(cases)},
        "cases": cases,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    total_events = sum(len(c["trace"]) for c in cases)
    print(f"wrote {OUT} ({OUT.stat().st_size / 1024:.0f} KB, {len(cases)} cases, {total_events} events)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
