"""Configuration: model, budgets, paths. Nothing here reads the clock or the network."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


DEFAULT_MODEL = os.environ.get("NIGHTSHIFT_MODEL", "gemini-3.1-flash-lite")
DEFAULT_FALLBACKS = os.environ.get("NIGHTSHIFT_FALLBACKS", "gemini-flash-lite-latest").split(",")


@dataclass
class Budgets:
    """Hard limits for one case. Exceeding any of them degrades the case to a handover."""
    max_steps: int = 6             # tool calls + agent turns
    max_model_calls: int = 20
    max_tokens: int = 120_000
    max_seconds: float = 240.0
    max_replans: int = 1


@dataclass
class Settings:
    model: str = DEFAULT_MODEL
    fallbacks: list = field(default_factory=lambda: list(DEFAULT_FALLBACKS))
    api_key_env: str = "GOOGLE_API_KEY"
    temperature: float = 0.2
    request_timeout: float = 90.0
    max_attempts: int = 4
    backoff_base: float = 1.6
    budgets: Budgets = field(default_factory=Budgets)
    memory_path: str = ":memory:"
    trace_dir: str = "docs/runs"
    offline: bool = False          # force the fake model (tests, CI)

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "")
