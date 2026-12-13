"""Case state and memory.

The state machine is deliberately explicit: a case can only move through the
transitions below, which is what keeps "the agent did something" auditable and
makes an illegal transition a programming error rather than a surprise.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from enum import Enum


class Phase(str, Enum):
    NEW = "new"
    TRIAGED = "triaged"
    INVESTIGATING = "investigating"
    DIAGNOSED = "diagnosed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    CLOSED = "closed"
    SILENCED = "silenced"
    ESCALATED = "escalated"
    DEGRADED = "degraded"      # budget or model failure: handed over instead of finished


ALLOWED = {
    Phase.NEW: {Phase.TRIAGED, Phase.DEGRADED},
    Phase.TRIAGED: {Phase.INVESTIGATING, Phase.SILENCED, Phase.DEGRADED},
    Phase.INVESTIGATING: {Phase.DIAGNOSED, Phase.ESCALATED, Phase.DEGRADED},
    Phase.DIAGNOSED: {Phase.AWAITING_APPROVAL, Phase.ESCALATED, Phase.DEGRADED},
    Phase.AWAITING_APPROVAL: {Phase.APPROVED, Phase.ESCALATED, Phase.DIAGNOSED, Phase.DEGRADED},
    Phase.APPROVED: {Phase.EXECUTING, Phase.DEGRADED},
    Phase.EXECUTING: {Phase.CLOSED, Phase.ESCALATED, Phase.DEGRADED},
    Phase.CLOSED: set(),
    Phase.SILENCED: set(),
    Phase.ESCALATED: set(),
    Phase.DEGRADED: set(),
}


class TransitionError(RuntimeError):
    pass


@dataclass
class Case:
    case_id: str
    alert: dict
    phase: Phase = Phase.NEW
    findings: list[dict] = field(default_factory=list)
    hypothesis: dict | None = None
    plan: list[dict] = field(default_factory=list)
    approvals: list[dict] = field(default_factory=list)
    outcomes: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def move(self, phase: Phase) -> None:
        if phase not in ALLOWED[self.phase]:
            raise TransitionError(f"{self.case_id}: {self.phase.value} -> {phase.value} is not allowed")
        self.phase = phase

    def add_finding(self, finding: dict) -> None:
        self.findings.append(finding)


class Memory:
    """SQLite store of resolved cases, retrieved by similarity."""

    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS cases (
                   case_id TEXT PRIMARY KEY,
                   signature TEXT NOT NULL,
                   summary TEXT NOT NULL,
                   resolution TEXT NOT NULL,
                   outcome TEXT NOT NULL,
                   payload TEXT NOT NULL
               )"""
        )
        self.conn.commit()

    def remember(self, case_id: str, signature: str, summary: str, resolution: str,
                 outcome: str, payload: dict | None = None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO cases (case_id, signature, summary, resolution, outcome, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (case_id, signature, summary, resolution, outcome,
             json.dumps(payload or {}, ensure_ascii=False)),
        )
        self.conn.commit()

    def all_cases(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM cases").fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self.conn.close()
