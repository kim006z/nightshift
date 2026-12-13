"""Model access.

One class (`GeminiClient`) does everything the agents need: a JSON-mode call
with a schema, bounded retries for the failures that actually happen on a free
tier (429, 500, 503, timeouts), token accounting, and a repair path when the
model returns something that is not the JSON we asked for.

`FakeModel` implements the same interface with scripted replies, so the whole
orchestrator can be tested without a key and without the network.
"""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import requests

from .config import Settings

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

RETRYABLE_STATUS = {408, 409, 413, 429, 500, 502, 503, 504}


class ModelError(RuntimeError):
    """Raised when the model cannot answer after every allowed attempt."""

    def __init__(self, message: str, *, attempts: int = 0, status: Optional[int] = None):
        super().__init__(message)
        self.attempts = attempts
        self.status = status


@dataclass
class ModelReply:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    attempts: int = 1
    model: str = ""
    repaired: bool = False

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


def extract_json(text: str) -> Any:
    """Pull the first JSON object out of a model reply.

    Gemini in JSON mode returns clean JSON, but a repair answer sometimes wraps
    it in a code fence or adds a sentence; this tolerates both.
    """
    if text is None:
        raise ValueError("empty reply")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    if start >= 0:
        depth = 0
        for i in range(start, len(cleaned)):
            if cleaned[i] == "{":
                depth += 1
            elif cleaned[i] == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(cleaned[start:i + 1])
    raise ValueError("no JSON object in reply: " + text[:120])


class GeminiClient:
    def __init__(self, settings: Settings, session: Optional[requests.Session] = None):
        self.settings = settings
        self.session = session or requests.Session()
        self.calls = 0
        self.tokens = 0
        self.last_status: Optional[int] = None

    # ------------------------------------------------------------------ public

    def complete(self, system: str, user: str, *, schema: Optional[dict] = None,
                 max_output_tokens: int = 1200) -> ModelReply:
        if not self.settings.api_key:
            raise ModelError("no API key in " + self.settings.api_key_env)
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": self.settings.temperature,
                "maxOutputTokens": max_output_tokens,
                "candidateCount": 1,
            },
        }
        if schema:
            payload["generationConfig"]["responseMimeType"] = "application/json"
            payload["generationConfig"]["responseSchema"] = schema

        last_error: Optional[Exception] = None
        for attempt in range(1, self.settings.max_attempts + 1):
            started = time.monotonic()
            try:
                response = self.session.post(
                    ENDPOINT.format(model=self.settings.model),
                    headers={"x-goog-api-key": self.settings.api_key,
                             "Content-Type": "application/json"},
                    data=json.dumps(payload),
                    timeout=self.settings.request_timeout,
                )
                self.last_status = response.status_code
                if response.status_code in RETRYABLE_STATUS:
                    raise ModelError(f"HTTP {response.status_code}", attempts=attempt,
                                     status=response.status_code)
                response.raise_for_status()
                data = response.json()
                candidate = data["candidates"][0]
                text = ""
                for part in candidate.get("content", {}).get("parts", []):
                    text += part.get("text", "")
                finish = candidate.get("finishReason", "")
                if finish == "MAX_TOKENS" and attempt < self.settings.max_attempts:
                    # The reply was cut off mid-JSON; ask again with more room.
                    max_output_tokens = min(int(max_output_tokens * 2.5), 8000)
                    payload["generationConfig"]["maxOutputTokens"] = max_output_tokens
                    raise ModelError("reply truncated (MAX_TOKENS)", attempts=attempt,
                                     status=413)
                usage = data.get("usageMetadata", {})
                tokens_in = int(usage.get("promptTokenCount", 0))
                tokens_out = int(usage.get("candidatesTokenCount", 0))
                self.calls += 1
                self.tokens += tokens_in + tokens_out
                return ModelReply(text=text, tokens_in=tokens_in, tokens_out=tokens_out,
                                  latency_ms=int((time.monotonic() - started) * 1000),
                                  attempts=attempt, model=self.settings.model)
            except (requests.RequestException, ModelError, KeyError, ValueError) as exc:
                last_error = exc
                status = getattr(exc, "status", None)
                if status is not None and status not in RETRYABLE_STATUS and status != 400:
                    raise ModelError(str(exc), attempts=attempt, status=status) from exc
                if attempt == self.settings.max_attempts:
                    break
                delay = (self.settings.backoff_base ** (attempt - 1)) * (0.8 + random.random() * 0.4)
                time.sleep(min(delay, 8.0))
        raise ModelError(f"model unavailable after {self.settings.max_attempts} attempts: {last_error}",
                         attempts=self.settings.max_attempts, status=self.last_status)

    def complete_json(self, system: str, user: str, *, schema: dict,
                      validate: Callable[[Any], Any], max_output_tokens: int = 1200) -> tuple[dict, ModelReply]:
        """Ask for JSON, validate it, and give the model exactly one repair chance."""
        reply = self.complete(system, user, schema=schema, max_output_tokens=max_output_tokens)
        try:
            return validate(extract_json(reply.text)), reply
        except Exception as exc:                      # noqa: BLE001 - any validation failure
            repair_prompt = (
                "Your previous reply was rejected: " + str(exc) + "\n"
                "Reply again with ONLY a JSON object that satisfies the schema. "
                "Previous reply:\n" + reply.text[:1500]
            )
            repaired = self.complete(system, repair_prompt, schema=schema,
                                     max_output_tokens=max_output_tokens)
            payload = validate(extract_json(repaired.text))
            combined = ModelReply(text=repaired.text,
                                  tokens_in=reply.tokens_in + repaired.tokens_in,
                                  tokens_out=reply.tokens_out + repaired.tokens_out,
                                  latency_ms=reply.latency_ms + repaired.latency_ms,
                                  attempts=reply.attempts + repaired.attempts,
                                  model=repaired.model, repaired=True)
            return payload, combined


class RoutedModel:
    """Try models in order and remember which one answered.

    Free tiers rate-limit without much warning, so the client treats a 429 or a
    timeout as a reason to move down the ladder instead of failing the case.
    """

    def __init__(self, settings: Settings, models: list[str], session=None):
        self.settings = settings
        self.models = models or [settings.model]
        self.session = session
        self.used: dict[str, int] = {}
        self.primary = self.models[0]

    def _client(self, model: str) -> GeminiClient:
        settings = Settings(**{**self.settings.__dict__, "model": model})
        return GeminiClient(settings, self.session)

    def complete_json(self, system: str, user: str, *, schema: dict, validate, max_output_tokens: int = 1200):
        last: Exception | None = None
        for model in self.models:
            try:
                client = self._client(model)
                payload, reply = client.complete_json(system, user, schema=schema, validate=validate,
                                                      max_output_tokens=max_output_tokens)
                self.used[model] = self.used.get(model, 0) + 1
                return payload, reply
            except ModelError as exc:
                last = exc
                continue
        raise ModelError(f"every model in the route failed: {last}", attempts=0)

    def complete(self, *args, **kwargs):  # pragma: no cover - parity with GeminiClient
        raise NotImplementedError


@dataclass
class FakeModel:
    """Scripted replies for tests: a list of (matcher, payload) pairs, in order.

    `reply_for(system, user)` is called by the agents when `offline` is set.
    A reply can be a dict (returned as JSON) or an Exception (raised as a
    ModelError) so the failure paths are testable too.
    """
    script: list = field(default_factory=list)
    calls: int = 0
    tokens: int = 0
    index: int = 0

    def complete_json(self, system: str, user: str, *, schema: dict,
                      validate: Callable[[Any], Any], max_output_tokens: int = 1200):
        self.calls += 1
        if self.index >= len(self.script):
            raise ModelError("script exhausted", attempts=1)
        item = self.script[self.index]
        self.index += 1
        if isinstance(item, Exception):
            raise item if isinstance(item, ModelError) else ModelError(str(item))
        payload = validate(item)
        return payload, ModelReply(text=json.dumps(item), tokens_in=10, tokens_out=20,
                                   latency_ms=1, model="fake", attempts=1)

    def complete(self, system: str, user: str, *, schema=None, max_output_tokens=1200) -> ModelReply:
        raise NotImplementedError("FakeModel only implements complete_json")
