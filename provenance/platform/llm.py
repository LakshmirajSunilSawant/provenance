"""LangChain model layer with production resilience.

Providers (PROVENANCE_LLM):
  * vertex    -> Claude on Vertex AI via langchain-google-vertexai
                 (ChatAnthropicVertex; needs GOOGLE_CLOUD_PROJECT + ADC)
  * anthropic -> Claude API via langchain-anthropic (ChatAnthropic)
  * openai-compatible -> a self-hosted server (vLLM, TGI) speaking the
                 /v1/chat/completions format, for deployments where no
                 document text may leave the network
  * none      -> no model; every caller has a deterministic fallback

Prompt caching: on Anthropic providers the system prompt is sent as a content
block marked cache_control ephemeral, so the fixed instructions are read from
cache on repeated calls. Cost: every call's usage (input, output, cache read,
cache write) is priced with PRICES (override with PROVENANCE_PRICES as JSON
{"model": [input, output, cache_read, cache_write]} in USD per million
tokens) and added to provenance_llm_cost_usd_total{route}.

Roles: "generation" (planner, answer writer, text-to-SQL) uses the generation
model; "judge" uses the smaller judge model. Structured output uses Claude's
native JSON-schema output (method="json_schema"), never forced tool choice,
which current models reject.

Resilience: per-provider circuit breaker, retries with exponential backoff and
jitter, a timeout on every call, and token accounting per route.
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import Settings, settings as load_settings
from .telemetry import LLM_COST, LLM_TOKENS, span

# USD per million tokens: input, output, cache read, cache write (5-minute TTL = 1.25x input).
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}


def prices() -> dict:
    p = dict(PRICES)
    raw = os.environ.get("PROVENANCE_PRICES", "")
    if raw:
        try:
            p.update({k: tuple(v) for k, v in json.loads(raw).items()})
        except (ValueError, TypeError):
            pass
    return p


def cost_usd(model: str, usage: dict) -> float:
    """Price one call's usage. Unknown models (e.g. self-hosted) cost 0 unless priced via PROVENANCE_PRICES."""
    pin, pout, pread, pwrite = prices().get(model, (0.0, 0.0, 0.0, 0.0))
    details = usage.get("input_token_details") or {}
    read = details.get("cache_read", 0) or 0
    write = details.get("cache_creation", 0) or 0
    fresh = max(0, usage.get("input_tokens", 0) - read - write)
    return (fresh * pin + read * pread + write * pwrite + usage.get("output_tokens", 0) * pout) / 1e6


class CostMeter:
    """Accumulates spend per answer (the agent opens one per request)."""
    _local = threading.local()

    @classmethod
    def start(cls) -> None:
        cls._local.total = 0.0
        cls._local.calls = 0

    @classmethod
    def add(cls, usd: float) -> None:
        if hasattr(cls._local, "total"):
            cls._local.total += usd
            cls._local.calls += 1

    @classmethod
    def read(cls) -> dict:
        return {"usd": round(getattr(cls._local, "total", 0.0), 6), "llm_calls": getattr(cls._local, "calls", 0)}


class LLMUnavailable(RuntimeError):
    pass


@dataclass
class CircuitBreaker:
    failure_threshold: int = 5
    reset_after_s: float = 30.0
    failures: int = 0
    opened_at: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def allow(self) -> bool:
        with self.lock:
            if self.failures < self.failure_threshold:
                return True
            if time.monotonic() - self.opened_at >= self.reset_after_s:
                self.failures = self.failure_threshold - 1  # half-open: one trial call
                return True
            return False

    def success(self) -> None:
        with self.lock:
            self.failures = 0

    def failure(self) -> None:
        with self.lock:
            self.failures += 1
            if self.failures >= self.failure_threshold:
                self.opened_at = time.monotonic()

    @property
    def state(self) -> str:
        return "open" if self.failures >= self.failure_threshold else "closed"


_BREAKERS: dict[str, CircuitBreaker] = {}


def breaker(provider: str) -> CircuitBreaker:
    return _BREAKERS.setdefault(provider, CircuitBreaker())


def build_chat_model(role: str = "generation", s: Settings | None = None, max_tokens: int = 4096):
    """Return a LangChain chat model for the role, or None when no provider is configured."""
    s = s or load_settings()
    model = s.judge_model if role == "judge" else s.generation_model
    effort = "low" if role == "judge" else "medium"
    if s.llm == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model, max_tokens=max_tokens, timeout=60, max_retries=0, effort=effort)
    if s.llm == "vertex":
        from langchain_google_vertexai.model_garden import ChatAnthropicVertex
        if not s.gcp_project:
            raise LLMUnavailable("PROVENANCE_LLM=vertex needs GOOGLE_CLOUD_PROJECT")
        return ChatAnthropicVertex(model_name=model, project=s.gcp_project, location=s.gcp_region, max_output_tokens=max_tokens)
    if s.llm == "openai-compatible":
        from .openai_compat import OpenAICompatChat
        if not s.openai_base_url:
            raise LLMUnavailable("PROVENANCE_LLM=openai-compatible needs PROVENANCE_OPENAI_BASE_URL")
        return OpenAICompatChat(s.openai_base_url, model, s.openai_api_key, max_tokens=max_tokens)
    return None


class ResilientLLM:
    """Wraps a LangChain chat model with breaker, retries, timeout and token accounting."""

    def __init__(self, model, provider: str = "llm", route: str = "generation", attempts: int = 3,
                 base_delay: float = 0.5, sleep: Callable[[float], None] = time.sleep):
        self.model = model
        self.provider = provider
        self.route = route
        self.attempts = attempts
        self.base_delay = base_delay
        self.sleep = sleep
        self.breaker = breaker(provider)

    @property
    def name(self) -> str:
        return getattr(self.model, "model", None) or getattr(self.model, "model_name", None) or type(self.model).__name__

    def _call(self, fn: Callable[[], Any]) -> Any:
        if not self.breaker.allow():
            raise LLMUnavailable(f"circuit open for {self.provider}")
        last: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            try:
                with span("llm.call", route=self.route, model=self.name, attempt=attempt):
                    out = fn()
                self.breaker.success()
                self._account(out)
                return out
            except Exception as e:  # provider errors vary by SDK; all are retried, then reported
                last = e
                self.breaker.failure()
                if attempt < self.attempts and self.breaker.allow():
                    d = self.base_delay * 2 ** (attempt - 1)
                    self.sleep(d + random.uniform(0, d / 2))
                else:
                    break
        raise LLMUnavailable(f"{self.provider} failed: {type(last).__name__}: {last}")

    def _account(self, out: Any) -> None:
        msg = out.get("raw") if isinstance(out, dict) else out
        usage = getattr(msg, "usage_metadata", None) or {}
        if usage:
            LLM_TOKENS.labels(self.route, "input").inc(usage.get("input_tokens", 0))
            LLM_TOKENS.labels(self.route, "output").inc(usage.get("output_tokens", 0))
            details = usage.get("input_token_details") or {}
            if details.get("cache_read"):
                LLM_TOKENS.labels(self.route, "cache_read").inc(details["cache_read"])
            usd = cost_usd(self.name, usage)
            LLM_COST.labels(self.route).inc(usd)
            CostMeter.add(usd)

    def _prep(self, messages: list) -> list:
        """Mark the system prompt for prompt caching on Anthropic providers."""
        if self.provider not in ("anthropic", "vertex"):
            return messages
        from langchain_core.messages import SystemMessage
        out = []
        for m in messages:
            if isinstance(m, tuple) and m[0] == "system" and isinstance(m[1], str):
                out.append(SystemMessage(content=[{"type": "text", "text": m[1], "cache_control": {"type": "ephemeral"}}]))
            else:
                out.append(m)
        return out

    def invoke(self, messages: list) -> str:
        messages = self._prep(messages)
        out = self._call(lambda: self.model.invoke(messages))
        content = out.content
        if isinstance(content, list):  # content blocks (text, thinking...)
            content = "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        return str(content)

    def stream(self, messages: list):
        """Yield text chunks. No retries mid-stream; a failure before the first chunk raises LLMUnavailable."""
        if not self.breaker.allow():
            raise LLMUnavailable(f"circuit open for {self.provider}")
        messages = self._prep(messages)
        last = None
        try:
            with span("llm.stream", route=self.route, model=self.name):
                for chunk in self.model.stream(messages):
                    last = chunk
                    c = chunk.content
                    if isinstance(c, list):
                        c = "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
                    if c:
                        yield str(c)
            self.breaker.success()
            if last is not None:
                self._account(last)
        except LLMUnavailable:
            raise
        except Exception as e:
            self.breaker.failure()
            raise LLMUnavailable(f"{self.provider} stream failed: {type(e).__name__}: {e}")

    def structured(self, schema: type, messages: list):
        """Native JSON-schema structured output; returns a validated instance."""
        try:
            runnable = self.model.with_structured_output(schema, method="json_schema", include_raw=True)
        except (TypeError, ValueError, NotImplementedError):
            runnable = self.model.with_structured_output(schema, include_raw=True)
        messages = self._prep(messages)
        out = self._call(lambda: runnable.invoke(messages))
        if out.get("parsing_error") or out.get("parsed") is None:
            raise LLMUnavailable(f"structured output failed: {out.get('parsing_error')}")
        return out["parsed"]


def get_llm(role: str = "generation", s: Settings | None = None) -> ResilientLLM | None:
    s = s or load_settings()
    model = build_chat_model(role, s)
    return ResilientLLM(model, provider=s.llm, route=role) if model is not None else None
