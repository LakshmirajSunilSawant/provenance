"""Minimal chat client for self-hosted OpenAI-compatible servers (vLLM, TGI, llama.cpp server).

PRD roadmap: "a self-hosted model path for customers who do not want any
document text sent to a hosted model". The client speaks the
/v1/chat/completions wire format over httpx and exposes the two methods the
rest of the platform uses (`invoke` and `with_structured_output`), so a
self-hosted model drops in behind ResilientLLM with the same breaker,
retries and accounting.

Configure with PROVENANCE_LLM=openai-compatible, PROVENANCE_OPENAI_BASE_URL
(e.g. http://vllm:8000/v1), PROVENANCE_GENERATION_MODEL / _JUDGE_MODEL, and
optionally PROVENANCE_OPENAI_API_KEY.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field


@dataclass
class _Msg:
    content: str
    usage_metadata: dict = field(default_factory=dict)


def _to_wire(messages) -> list[dict]:
    out = []
    for m in messages:
        if isinstance(m, tuple):
            role, content = m
        else:
            role, content = getattr(m, "type", "user"), m.content
        role = {"human": "user", "ai": "assistant"}.get(role, role)
        if isinstance(content, list):
            content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
        out.append({"role": role, "content": content})
    return out


class OpenAICompatChat:
    def __init__(self, base_url: str, model: str, api_key: str = "", max_tokens: int = 4096, timeout: float = 60,
                 client=None, json_mode: str | None = None):
        import os
        import httpx
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.max_tokens = max_tokens
        # json_schema: the server enforces the schema (OpenAI, vLLM). json_object: the server only
        # guarantees valid JSON, so the schema goes into the prompt (DeepSeek and others).
        self.json_mode = json_mode or os.environ.get("PROVENANCE_OPENAI_JSON_MODE", "json_schema")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = client or httpx.Client(timeout=timeout, headers=headers)

    def _post(self, body: dict) -> dict:
        r = self.client.post(f"{self.base_url}/chat/completions", json=body)
        r.raise_for_status()
        return r.json()

    def _msg(self, data: dict) -> _Msg:
        u = data.get("usage") or {}
        return _Msg(data["choices"][0]["message"].get("content") or "",
                    {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0)})

    def invoke(self, messages) -> _Msg:
        return self._msg(self._post({"model": self.model, "messages": _to_wire(messages), "max_tokens": self.max_tokens}))

    def with_structured_output(self, schema, method: str = "json_schema", include_raw: bool = True):
        chat = self

        class _Runnable:
            def invoke(self, messages):
                wire = _to_wire(messages)
                if chat.json_mode == "json_object":
                    wire = [{"role": "system", "content": "Reply with one JSON object only, no prose, matching this "
                             "JSON Schema:\n" + json.dumps(schema.model_json_schema())}] + wire
                    fmt = {"type": "json_object"}
                else:
                    fmt = {"type": "json_schema",
                           "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}
                body = {"model": chat.model, "messages": wire, "max_tokens": chat.max_tokens, "response_format": fmt}
                raw = chat._msg(chat._post(body))
                try:
                    parsed, err = schema.model_validate(json.loads(raw.content)), None
                except Exception as e:   # invalid JSON or schema mismatch is reported, not raised
                    parsed, err = None, e
                return {"raw": raw, "parsed": parsed, "parsing_error": err}
        return _Runnable()
