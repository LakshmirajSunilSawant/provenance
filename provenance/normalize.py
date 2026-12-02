"""Value and scope normalization.

Deterministic comparison is the first line of defence against false conflicts:
"$75 per day", "USD 75 daily" and "75 dollars a day" must compare equal, and
"36 months" must equal "3 years". Everything here is pure and unit tested.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------

_WORD_NUMBERS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "hundred": 100,
}
NUM = r"(?:\d[\d,]*(?:\.\d+)?|" + "|".join(sorted(_WORD_NUMBERS, key=len, reverse=True)) + r")"


def parse_number(text: str) -> float | None:
    t = text.strip().lower().replace(",", "")
    if t in _WORD_NUMBERS:
        return float(_WORD_NUMBERS[t])
    try:
        return float(t)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------

# Durations normalise to minutes. Months are exactly 1/12 year so that
# "36 months" == "3 years".
_DURATION_MINUTES = {
    "minute": 1, "min": 1, "hour": 60, "hr": 60, "day": 1440,
    "business day": 1440 * 7 / 5, "working day": 1440 * 7 / 5,
    "week": 10080, "month": 525600 / 12, "year": 525600,
}
_DURATION_RE = r"(business day|working day|minute|min|hour|hr|day|week|month|year)s?"

_RATE_ALIASES = {
    "per day": "day", "a day": "day", "daily": "day", "each day": "day",
    "per night": "night", "a night": "night", "nightly": "night", "each night": "night",
    "per month": "month", "a month": "month", "monthly": "month", "each month": "month",
    "per year": "year", "a year": "year", "annually": "year", "per annum": "year", "yearly": "year",
    "each year": "year",
    "per week": "week", "a week": "week", "weekly": "week",
    "per minute": "minute", "a minute": "minute",
    "per hour": "hour", "an hour": "hour", "hourly": "hour",
    "per mile": "mile", "a mile": "mile",
    "per seat per month": "seat-month", "per user per month": "seat-month",
    "per seat monthly": "seat-month", "per seat each month": "seat-month",
    "per seat per year": "seat-year", "per user per year": "seat-year",
}
_RATE_RE = "(" + "|".join(sorted((re.escape(k) for k in _RATE_ALIASES), key=len, reverse=True)) + ")"

_CURRENCY = {
    "$": "USD", "usd": "USD", "us$": "USD", "dollars": "USD", "dollar": "USD",
    "€": "EUR", "eur": "EUR", "euros": "EUR", "euro": "EUR",
    "£": "GBP", "gbp": "GBP", "pounds": "GBP",
    "₹": "INR", "inr": "INR", "rupees": "INR",
}


@dataclass(frozen=True)
class Value:
    """A normalised value. `dim` decides comparability."""

    dim: str                 # money | duration | percent | count | text | status | reference
    magnitude: float | None  # canonical magnitude (USD amount, minutes, percent, count)
    unit: str = ""           # currency code, count noun, or text payload
    rate: str = ""           # per-unit qualifier ("day", "seat-month", ...)
    raw: str = ""

    def key(self) -> tuple:
        mag = None if self.magnitude is None else round(self.magnitude, 6)
        return (self.dim, mag, self.unit, self.rate)

    def comparable(self, other: "Value") -> bool:
        if self.dim != other.dim:
            return False
        if self.dim == "money" and self.unit != other.unit:
            return False  # cross-currency needs FX: hand to the judge
        if self.dim == "count" and self.unit != other.unit:
            return False
        return True

    def display(self) -> str:
        return self.raw or str(self.magnitude)


def _rate(text: str | None) -> str:
    if not text:
        return ""
    return _RATE_ALIASES.get(text.lower().strip(), text.lower().strip())


_MONEY_PATTERNS = [
    # $75 per day / USD 75 per day / € 40 a night
    re.compile(r"(?P<cur>US\$|\$|€|£|₹|USD|EUR|GBP|INR)\s?(?P<num>\d[\d,]*(?:\.\d+)?)(?:\s+" + _RATE_RE + r")?", re.I),
    # 75 USD per day / 75 dollars a day
    re.compile(r"(?P<num>" + NUM + r")\s+(?P<cur>USD|EUR|GBP|INR|dollars?|euros?|pounds|rupees)(?:\s+" + _RATE_RE + r")?", re.I),
]
_PERCENT = re.compile(r"(?P<num>" + NUM + r")\s?(?:%|percent\b)", re.I)
_DURATION = re.compile(r"(?:every\s+)?(?P<num>" + NUM + r")\s+" + _DURATION_RE + r"\b(?:\s+" + _RATE_RE + r")?", re.I)
_COUNT = re.compile(r"(?P<num>\d[\d,]*)\s+(?P<noun>requests|calls|seats|users|events|messages|attempts)\s+" + _RATE_RE, re.I)


@dataclass
class ValueMatch:
    value: Value
    start: int
    end: int


def find_values(text: str) -> list[ValueMatch]:
    """Find every normalised value expression in `text`, non-overlapping, in order."""
    found: list[ValueMatch] = []

    def overlaps(s: int, e: int) -> bool:
        return any(not (e <= m.start or s >= m.end) for m in found)

    for pat in _MONEY_PATTERNS:
        for m in pat.finditer(text):
            if overlaps(m.start(), m.end()):
                continue
            num = parse_number(m.group("num"))
            if num is None:
                continue
            cur = _CURRENCY.get(m.group("cur").lower(), m.group("cur").upper())
            rate = _rate(m.group(m.lastindex) if m.lastindex and m.lastindex > 2 else None)
            found.append(ValueMatch(Value("money", num, cur, rate, m.group(0)), m.start(), m.end()))
    for m in _COUNT.finditer(text):
        if overlaps(m.start(), m.end()):
            continue
        num = parse_number(m.group("num"))
        found.append(ValueMatch(Value("count", num, m.group("noun").lower(), _rate(m.group(3)), m.group(0)), m.start(), m.end()))
    for m in _PERCENT.finditer(text):
        if overlaps(m.start(), m.end()):
            continue
        num = parse_number(m.group("num"))
        if num is not None:
            found.append(ValueMatch(Value("percent", num, "", "", m.group(0)), m.start(), m.end()))
    for m in _DURATION.finditer(text):
        if overlaps(m.start(), m.end()):
            continue
        num = parse_number(m.group("num"))
        unit = m.group(2).lower()
        if num is None:
            continue
        minutes = num * _DURATION_MINUTES[unit]
        rate = _rate(m.group(3)) if m.lastindex and m.lastindex >= 3 else ""
        found.append(ValueMatch(Value("duration", minutes, "", rate, m.group(0)), m.start(), m.end()))
    found.sort(key=lambda v: v.start)
    return found


def text_value(text: str, dim: str = "text") -> Value:
    norm = re.sub(r"[`'\"]", "", text.lower())
    norm = re.sub(r"\b(the|team|squad|group)\b", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip(" .")
    return Value(dim, None, norm, "", text.strip())


def values_equal(a: Value, b: Value) -> bool:
    if not a.comparable(b):
        return False
    if a.dim in ("text", "status", "reference"):
        return a.unit == b.unit
    if a.rate and b.rate and a.rate != b.rate:
        return False
    if a.magnitude is None or b.magnitude is None:
        return False
    return abs(a.magnitude - b.magnitude) <= 1e-6 * max(1.0, abs(a.magnitude))


# --------------------------------------------------------------------------
# Scope
# --------------------------------------------------------------------------

SCOPE_LEXICON: dict[str, dict[str, list[str]]] = {
    "region": {
        "US": [r"\bUS\b", r"\bU\.S\.", r"United States", r"US-based"],
        "EU": [r"\bEU\b", r"European Union", r"\bEurope\b", r"EU-based"],
        "UK": [r"\bUK\b", r"United Kingdom"],
        "APAC": [r"\bAPAC\b", r"Asia[- ]Pacific"],
        "IN": [r"\bIndia\b"],
        "LATAM": [r"\bLATAM\b", r"Latin America"],
    },
    "employment": {
        "full-time": [r"full[- ]time"],
        "contractor": [r"contractors?\b"],
        "intern": [r"interns?\b"],
        "part-time": [r"part[- ]time"],
    },
    "tier": {
        "free": [r"\bFree tier\b", r"\bFree plan\b"],
        "team": [r"\bTeam tier\b", r"\bTeam plan\b"],
        "enterprise": [r"\bEnterprise tier\b", r"\bEnterprise plan\b", r"\bEnterprise customers\b"],
    },
    "environment": {
        "production": [r"\bproduction\b", r"\bprod\b"],
        "staging": [r"\bstaging\b"],
    },
}
_SCOPE_RES = {
    dim: {val: re.compile("|".join(pats), re.I) for val, pats in vals.items()}
    for dim, vals in SCOPE_LEXICON.items()
}


@dataclass(frozen=True)
class Scope:
    """Scope as dimension -> allowed values. A missing dimension means 'all'."""

    dims: tuple[tuple[str, frozenset[str]], ...] = field(default_factory=tuple)

    @staticmethod
    def of(d: dict[str, set[str] | frozenset[str]]) -> "Scope":
        return Scope(tuple(sorted((k, frozenset(v)) for k, v in d.items() if v)))

    def as_dict(self) -> dict[str, list[str]]:
        return {k: sorted(v) for k, v in self.dims}

    @property
    def universal(self) -> bool:
        return not self.dims

    def label(self) -> str:
        if self.universal:
            return "everyone"
        return "; ".join(f"{k}={'/'.join(sorted(v))}" for k, v in self.dims)

    def relation(self, other: "Scope") -> str:
        """'equal', 'disjoint' or 'overlap'."""
        a, b = dict(self.dims), dict(other.dims)
        if a == b:
            return "equal"
        for dim in set(a) & set(b):
            if not (a[dim] & b[dim]):
                return "disjoint"
        return "overlap"


def find_scope(text: str) -> tuple[Scope, list[tuple[int, int]]]:
    """Extract scope dimensions mentioned in `text`; returns spans for removal."""
    d: dict[str, set[str]] = {}
    spans: list[tuple[int, int]] = []
    for dim, vals in _SCOPE_RES.items():
        for val, rx in vals.items():
            for m in rx.finditer(text):
                d.setdefault(dim, set()).add(val)
                spans.append((m.start(), m.end()))
    return Scope.of(d), spans


def scope_from_dict(d: dict[str, list[str]] | None) -> Scope:
    return Scope.of({k: set(v) for k, v in (d or {}).items()})
