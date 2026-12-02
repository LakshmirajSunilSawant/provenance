"""Token-aware context packing.

Evidence is packed into a token budget in priority order. Rules:

* a passage that is cited (it backs a claim the answer uses, or it is one side
  of an open conflict) is never truncated: it goes in whole or the packer
  makes room by dropping lower-priority passages;
* other passages are added whole while they fit, and the last one may be cut
  at a sentence boundary;
* the report lists what was dropped, so the trace shows why a passage is
  missing.

Token counting: with the Anthropic provider configured, `anthropic_counter()`
uses the Messages count_tokens endpoint (exact, one request per count, so it
is used for the final check, not per passage). Offline the packer uses an
approximation of 4 characters per token, labelled as such in the report.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable


def approx_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


@dataclass
class Passage:
    text: str
    priority: float = 0.0
    cited: bool = False
    label: str = ""


@dataclass
class Packed:
    text: str
    tokens: int
    included: list[str] = field(default_factory=list)
    truncated: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    counter: str = "approx-4-chars"
    over_budget: bool = False


def pack(passages: list[Passage], budget: int, counter: Callable[[str], int] = approx_tokens,
         counter_name: str = "approx-4-chars", sep: str = "\n\n") -> Packed:
    cited = [p for p in passages if p.cited]
    rest = sorted((p for p in passages if not p.cited), key=lambda p: -p.priority)
    out, used = [], 0
    rep = Packed("", 0, counter=counter_name)
    sep_t = counter(sep) if sep.strip() else 1
    for p in sorted(cited, key=lambda p: -p.priority):
        t = counter(p.text) + sep_t
        out.append(p.text)                 # cited passages always go in whole
        used += t
        rep.included.append(p.label)
    if used > budget:
        rep.over_budget = True             # never truncate a cited passage, even when over
    for p in rest:
        t = counter(p.text) + sep_t
        if used + t <= budget:
            out.append(p.text)
            used += t
            rep.included.append(p.label)
            continue
        room = budget - used - sep_t
        if room > 20:
            cut = _cut(p.text, room, counter)
            if cut:
                out.append(cut)
                used += counter(cut) + sep_t
                rep.truncated.append(p.label)
                continue
        rep.dropped.append(p.label)
    rep.text = sep.join(out)
    rep.tokens = used
    return rep


def _cut(text: str, room: int, counter) -> str:
    sents = re.split(r"(?<=[.!?])\s+", text)
    kept = []
    for s in sents:
        if counter(" ".join(kept + [s])) > room:
            break
        kept.append(s)
    return " ".join(kept)


def anthropic_counter(model: str):
    """Exact counts from the Anthropic count_tokens endpoint (needs ANTHROPIC_API_KEY)."""
    import anthropic
    client = anthropic.Anthropic()

    def count(text: str) -> int:
        r = client.messages.count_tokens(model=model, messages=[{"role": "user", "content": text}])
        return r.input_tokens
    return count
