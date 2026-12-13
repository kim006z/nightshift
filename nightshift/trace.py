"""Traces.

Every event in a case is appended here: agent turns, model usage, tool calls,
guardrail decisions, approvals. The file is JSONL (one event per line) and the
same events feed the case-room viewer, so what a judge replays is exactly what
happened.
"""
from __future__ import annotations

import json
import pathlib
import time
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Trace:
    case_id: str
    events: list[dict] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)

    def add(self, kind: str, **payload: Any) -> dict:
        event = {
            "seq": len(self.events) + 1,
            "t": round(time.monotonic() - self.started, 3),
            "kind": kind,
        }
        event.update({k: v for k, v in payload.items() if v is not None})
        self.events.append(event)
        return event

    def of_kind(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["kind"] == kind]

    def summary(self) -> dict:
        return {
            "events": len(self.events),
            "model_calls": len(self.of_kind("model")),
            "tool_calls": len(self.of_kind("tool")),
            "guardrails": len(self.of_kind("guardrail")),
            "elapsed_s": round(time.monotonic() - self.started, 2),
        }

    def write(self, path: str | pathlib.Path) -> pathlib.Path:
        target = pathlib.Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            for event in self.events:
                handle.write(json.dumps({"case": self.case_id, **event}, ensure_ascii=False) + "\n")
        return target


def read_trace(path: str | pathlib.Path) -> list[dict]:
    rows = []
    with pathlib.Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows
