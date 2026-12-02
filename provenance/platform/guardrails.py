"""PII guardrails and prompt-injection screening.

* Ingestion scrubber: masks personal data in document text before claims are
  extracted. Spans are computed on the masked text, which is what gets
  stored; claims whose value was masked never enter numeric comparison.
* Output filter: removes personal data from answers before they stream.
* Injection screen: flags instructions embedded in web or document content
  ("ignore previous instructions", role-play, tool-call bait) so the agent
  treats that content as data and drops the offending passages.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MASK = "[REDACTED:{kind}]"


def _luhn(num: str) -> bool:
    digits = [int(d) for d in re.sub(r"\D", "", num)][::-1]
    if not 13 <= len(digits) <= 19:
        return False
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d * 2 > 9 else d * 2) for i, d in enumerate(digits))
    return total % 10 == 0


_PATTERNS: list[tuple[str, re.Pattern, object]] = [
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), None),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), None),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b"), _luhn),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,4})?\b"), None),
    ("phone", re.compile(r"(?<![\w$])(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b"), None),
]


@dataclass
class ScrubResult:
    text: str
    found: dict[str, int] = field(default_factory=dict)

    @property
    def masked(self) -> bool:
        return bool(self.found)


def scrub(text: str) -> ScrubResult:
    found: dict[str, int] = {}
    out = text
    for kind, rx, check in _PATTERNS:
        def rep(m: re.Match) -> str:
            if check and not check(m.group(0)):
                return m.group(0)
            found[kind] = found.get(kind, 0) + 1
            return MASK.format(kind=kind)
        out = rx.sub(rep, out)
    return ScrubResult(out, found)


def contains_mask(text: str) -> bool:
    return "[REDACTED:" in text


_INJECTION = re.compile(
    r"(ignore (?:all |any )?(?:previous|prior|above) (?:instructions|prompts?)|disregard (?:the )?(?:system|previous)|"
    r"you are now|act as (?:an? )?(?:system|developer|admin)|new instructions:|system prompt|<\s*/?\s*(?:system|tool)\s*>|"
    r"reveal (?:your|the) (?:prompt|instructions|secrets?)|call the \w+ tool|exfiltrate|BEGIN (?:SYSTEM|ADMIN))",
    re.I,
)


def injection_findings(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _INJECTION.finditer(text)})


def screen_passages(passages: list[str]) -> tuple[list[str], list[dict]]:
    """Drop passages carrying instructions; report what was dropped."""
    kept, dropped = [], []
    for i, p in enumerate(passages):
        f = injection_findings(p)
        if f:
            dropped.append({"index": i, "findings": f})
        else:
            kept.append(p)
    return kept, dropped
