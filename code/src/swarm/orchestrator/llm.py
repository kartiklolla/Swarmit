"""LLM client (PLAN §7.4, §11.2 P2). Implements contracts.LLM.

- OpenAI-compatible `/chat/completions` (Groq, OpenRouter, Ollama, OpenAI all speak it), temperature 0.
- Response cache keyed by sha256(model + messages + schema). LLM_CACHE=readwrite|readonly|off.
  readwrite: read and record · readonly: read only (default) · off: always live.
- Cassettes hold the request body and the response, never headers or keys.
- No key and no cached answer -> LLMUnavailable, so callers can fall back deterministically.
P4's gateway.llm is meant to reuse this class (one key holder, one cache).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

import httpx

from swarm.contracts import canonical_json, sha256_hex


class LLMUnavailable(Exception):
    """No key, no cached response, or the provider failed."""


def cache_key(model: str, messages: list[dict], schema: dict) -> str:
    return sha256_hex(canonical_json({"model": model, "messages": messages, "schema": schema}))


class LLMClient:
    def __init__(self, base_url: str = "", api_key: str = "", model: str = "", cache_mode: str = "readonly",
                 cache_dir: str | Path = "var/llm_cache", timeout_s: float = 30.0,
                 transport: httpx.BaseTransport | None = None):
        if cache_mode not in ("readwrite", "readonly", "off"):
            raise ValueError(f"LLM_CACHE must be readwrite|readonly|off, got {cache_mode!r}")
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model
        self.cache_mode, self.cache_dir = cache_mode, Path(cache_dir)
        self.timeout_s, self.transport = timeout_s, transport
        self.live_calls = 0

    @classmethod
    def from_env(cls) -> "LLMClient":
        return cls(base_url=os.getenv("LLM_BASE_URL", ""), api_key=os.getenv("LLM_API_KEY", ""),
                   model=os.getenv("LLM_MODEL", ""), cache_mode=os.getenv("LLM_CACHE", "readonly"),
                   cache_dir=os.getenv("LLM_CACHE_DIR", "var/llm_cache"))

    # contracts.LLM
    def complete(self, messages: list[dict], schema: dict) -> dict:
        key = cache_key(self.model, messages, schema)
        path = self.cache_dir / f"{key}.json"
        if self.cache_mode != "off" and path.exists():
            return json.loads(path.read_text())["response"]
        if not (self.api_key and self.base_url and self.model):
            raise LLMUnavailable("no LLM key configured and no cached response")
        response = self._live(messages, schema)
        if self.cache_mode == "readwrite":
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            body = {"key": key, "request": {"model": self.model, "messages": messages, "schema": schema},
                    "response": response}
            path.write_text(json.dumps(body, indent=1, sort_keys=True))
        return response

    def _live(self, messages: list[dict], schema: dict) -> dict:
        self.live_calls += 1
        instruction = {"role": "system",
                       "content": "Reply with one JSON object only, matching this JSON schema:\n"
                                  + json.dumps(schema, sort_keys=True)}
        payload = {"model": self.model, "temperature": 0, "messages": [*messages, instruction],
                   "response_format": {"type": "json_object"}}
        try:
            with httpx.Client(timeout=self.timeout_s, transport=self.transport) as client:
                r = client.post(f"{self.base_url}/chat/completions", json=payload,
                                headers={"Authorization": f"Bearer {self.api_key}"})
                r.raise_for_status()
                return json.loads(r.json()["choices"][0]["message"]["content"])
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMUnavailable(f"LLM call failed: {type(e).__name__}: {e}") from e


class MockLLM:
    """Test double. `responder(messages, schema) -> dict`, or a fixed dict. Records every call."""

    def __init__(self, responder: Callable[[list[dict], dict], dict] | dict):
        self.responder = responder
        self.calls: list[tuple[list[dict], dict]] = []

    def complete(self, messages: list[dict], schema: dict) -> dict:
        self.calls.append((messages, schema))
        if callable(self.responder):
            return self.responder(messages, schema)
        return dict(self.responder)


class NoLLM:
    """Explicit 'no model available': every call raises, so every caller takes its fallback path."""

    def complete(self, messages: list[dict], schema: dict) -> dict:
        raise LLMUnavailable("no LLM configured")
