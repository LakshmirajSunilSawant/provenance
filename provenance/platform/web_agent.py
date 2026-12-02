"""Tavily web research agent restricted to allowlisted domains.

Web content is untrusted: every result is screened for prompt-injection
instructions and dropped if it carries any, results outside the allowlist are
discarded even if the provider returns them, and personal data is masked.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse

from .guardrails import injection_findings, scrub
from .telemetry import span


@dataclass
class WebResult:
    query: str
    results: list[dict] = field(default_factory=list)   # {title, url, content}
    dropped: list[dict] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.results) and not self.error


def _allowed(url: str, allowlist: list[str]) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in allowlist)


class WebAgent:
    def __init__(self, api_key: str, allowlist: list[str], client=None, max_results: int = 5):
        self.allowlist = [d.lower() for d in allowlist]
        self.max_results = max_results
        self.client = client
        if self.client is None and api_key:
            from tavily import TavilyClient
            self.client = TavilyClient(api_key=api_key)

    @property
    def enabled(self) -> bool:
        return self.client is not None and bool(self.allowlist)

    def search(self, query: str) -> WebResult:
        out = WebResult(query)
        if not self.enabled:
            out.error = "web research is not configured (set TAVILY_API_KEY)"
            return out
        with span("agent.web", domains=",".join(self.allowlist)):
            try:
                raw = self.client.search(query=query, max_results=self.max_results, include_domains=self.allowlist,
                                         search_depth="basic")
            except Exception as e:
                out.error = f"tavily error: {type(e).__name__}"
                return out
            for r in raw.get("results", []):
                url, content = r.get("url", ""), r.get("content", "")
                if not _allowed(url, self.allowlist):
                    out.dropped.append({"url": url, "reason": "domain not allowlisted"})
                    continue
                f = injection_findings(content + " " + r.get("title", ""))
                if f:
                    out.dropped.append({"url": url, "reason": "prompt-injection screen", "findings": f})
                    continue
                out.results.append({"title": scrub(r.get("title", "")).text, "url": url, "content": scrub(content).text[:1200]})
        return out
