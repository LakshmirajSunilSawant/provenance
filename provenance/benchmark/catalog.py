"""Entity catalog and surface-form renderers for the synthetic corpus.

Every value can be rendered several ways that a correct system must treat as
equal ("$75 per day" / "USD 75 daily" / "75 dollars a day"; "36 months" /
"3 years"). Ground truth uses the generator's own numbers, never the parser.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine",
          10: "ten", 12: "twelve", 14: "fourteen", 15: "fifteen", 20: "twenty", 30: "thirty", 60: "sixty", 90: "ninety"}


@dataclass
class EntitySpec:
    id: str
    canonical: str
    aliases: list[str]
    kind: str            # money | duration | percent | count
    unit: str            # rate for money; base unit for duration; noun for count
    values: list[float]
    domain: str          # hr | finance | security | ops | pricing
    scope_dim: str       # region | tier | environment
    rate: str = ""       # for count, rate basis
    verb_form: str = ""  # optional "Passwords are rotated every" style template
    seen_aliases: int = 2  # how many surface forms the alias table is seeded with

    @property
    def predicate(self) -> str:
        return {"money": "amount", "duration": "duration", "percent": "rate", "count": "quantity"}[self.kind]


@dataclass
class ServiceSpec:
    name: str
    owner: str
    fate: str = "active"          # active | retired | renamed
    replacement: str = ""
    retired_on: str = ""


DOMAIN_TEAM = {
    "hr": "People Ops", "finance": "Finance Ops", "security": "Security Engineering",
    "ops": "SRE", "pricing": "Pricing", "services": "Platform Architecture",
}
DOMAIN_SENSITIVITY = {"hr": "hr", "finance": "finance", "security": "security", "ops": "general", "pricing": "finance",
                      "services": "general"}
DOMAIN_DOC_TYPES = {
    "hr": ["policy", "policy", "meeting"], "finance": ["policy", "meeting"], "security": ["policy", "runbook"],
    "ops": ["runbook", "architecture", "meeting"], "pricing": ["pricing", "pricing", "meeting"],
    "services": ["runbook", "architecture"],
}
SCOPE_VALUES = {
    "region": ["US", "EU", "UK", "APAC", "IN", "LATAM"],
    "tier": ["team", "enterprise", "free"],
    "environment": ["production", "staging"],
}
SECOND_DIM = {"region": ("employment", "full-time"), "tier": ("region", "EU"), "environment": ("region", "EU")}


def _e(id_, canonical, aliases, kind, unit, values, domain, dim, rate="", verb=""):
    return EntitySpec(id_, canonical, aliases, kind, unit, values, domain, dim, rate, verb)


def build_catalog() -> list[EntitySpec]:
    cat = [
        _e("intl_meal", "international travel meal allowance", ["international meal per diem", "meal allowance for international travel", "overseas meal allowance"], "money", "day", [60, 65, 70, 75, 80, 85, 90], "hr", "region"),
        _e("dom_meal", "domestic travel meal allowance", ["domestic meal per diem", "meal allowance for domestic travel"], "money", "day", [35, 40, 45, 50, 55], "hr", "region"),
        _e("hotel_cap", "hotel nightly rate cap", ["maximum hotel rate", "nightly lodging cap", "hotel rate limit"], "money", "night", [180, 200, 225, 250, 275, 300], "hr", "region"),
        _e("laptop", "laptop refresh cycle", ["laptop replacement cycle", "laptop refresh interval"], "duration", "year", [2, 3, 4, 5], "hr", "region"),
        _e("pto", "annual PTO allowance", ["paid time off allowance", "vacation allowance", "PTO entitlement"], "duration", "day", [15, 18, 20, 22, 25, 28, 30], "hr", "region", rate="per year"),
        _e("parental", "paid parental leave", ["parental leave entitlement", "paid parental leave period"], "duration", "week", [12, 16, 18, 20, 24, 26], "hr", "region"),
        _e("remote_stipend", "remote work stipend", ["home internet stipend", "remote stipend"], "money", "month", [40, 50, 60, 75, 100], "hr", "region"),
        _e("ld_budget", "learning and development budget", ["L&D budget", "training budget"], "money", "year", [1000, 1500, 2000, 2500, 3000], "hr", "region"),
        _e("referral", "employee referral bonus", ["referral bonus", "referral award"], "money", "", [1000, 2000, 2500, 3000, 5000], "hr", "region"),
        _e("probation", "probation period", ["probationary period", "new hire probation period"], "duration", "month", [3, 6], "hr", "region"),
        _e("notice", "resignation notice period", ["notice period", "notice period for resignation"], "duration", "week", [2, 4, 6, 8], "hr", "region"),
        _e("expense_deadline", "expense report submission deadline", ["expense submission deadline", "deadline for expense reports"], "duration", "day", [30, 45, 60, 90], "hr", "region"),
        _e("mileage", "mileage reimbursement rate", ["mileage rate", "car mileage reimbursement"], "money", "mile", [0.58, 0.62, 0.65, 0.67, 0.70], "hr", "region"),
        _e("wellness", "wellness reimbursement", ["wellness stipend", "wellness benefit"], "money", "year", [300, 500, 600, 750], "hr", "region"),
        _e("approval", "expense approval threshold", ["manager approval threshold", "expense approval limit"], "money", "", [500, 1000, 2500, 5000], "finance", "region"),
        _e("payment_terms", "invoice payment terms", ["vendor payment terms", "payment terms for invoices"], "duration", "day", [30, 45, 60], "finance", "region"),
        _e("po_threshold", "purchase order threshold", ["PO threshold", "purchase order requirement threshold"], "money", "", [2500, 5000, 10000], "finance", "region"),
        _e("corp_card", "corporate card monthly limit", ["corporate card limit", "company card monthly limit"], "money", "month", [2000, 5000, 10000], "finance", "region"),
        _e("pw_rotation", "password rotation interval", ["password expiry period", "password change interval"], "duration", "day", [60, 90, 180], "security", "region", verb="Passwords are rotated every"),
        _e("session_timeout", "session timeout", ["idle session timeout", "inactivity timeout"], "duration", "minute", [10, 15, 30, 60], "security", "region"),
        _e("access_review", "access review cycle", ["user access review frequency", "access recertification cycle"], "duration", "month", [3, 6, 12], "security", "region"),
        _e("incident_report", "security incident reporting window", ["incident reporting deadline", "security incident reporting deadline"], "duration", "hour", [1, 4, 24], "security", "region"),
        _e("key_rotation", "encryption key rotation period", ["key rotation interval", "KMS key rotation period"], "duration", "day", [90, 180, 365], "security", "region"),
        _e("mfa_deadline", "MFA enrollment deadline", ["multi-factor enrollment deadline", "MFA setup deadline"], "duration", "day", [7, 14, 30], "security", "region"),
        _e("vuln_sla", "critical vulnerability patch window", ["critical patch SLA", "critical vulnerability patch deadline"], "duration", "day", [7, 14, 30], "security", "region"),
        _e("sev1", "SEV1 response time", ["SEV1 acknowledgement time", "SEV1 response target"], "duration", "minute", [5, 10, 15, 30], "ops", "environment"),
        _e("sev2", "SEV2 response time", ["SEV2 acknowledgement time", "SEV2 response target"], "duration", "minute", [30, 60, 120], "ops", "environment"),
        _e("oncall", "on-call rotation length", ["on-call shift length", "pager rotation length"], "duration", "week", [1, 2], "ops", "environment"),
        _e("backup", "database backup frequency", ["database backup interval", "DB backup cadence"], "duration", "hour", [6, 12, 24], "ops", "environment"),
        _e("log_retention", "application log retention period", ["log retention period", "application log retention"], "duration", "day", [30, 90, 365], "ops", "environment"),
        _e("data_retention", "customer data retention period", ["customer record retention period", "customer data retention"], "duration", "year", [1, 3, 7], "ops", "environment"),
        _e("rate_limit", "public API rate limit", ["API rate limit", "public API request limit"], "count", "requests", [600, 1000, 1200, 5000], "ops", "environment", rate="per minute"),
        _e("deploy_freeze", "holiday deployment freeze", ["holiday code freeze", "holiday deployment freeze window"], "duration", "day", [7, 10, 14], "ops", "environment"),
        _e("rto", "recovery time objective", ["disaster recovery time objective", "RTO target"], "duration", "hour", [1, 4, 8, 24], "ops", "environment"),
    ]
    for p in ["Atlas", "Beacon", "Cobalt", "Delta"]:
        k = p.lower()
        cat += [
            _e(f"{k}_price", f"{p} list price", [f"{p} seat price", f"{p} per-seat price"], "money", "seat-month", [19, 25, 29, 39, 49, 59, 79, 99], "pricing", "tier"),
            _e(f"{k}_discount", f"{p} maximum sales discount", [f"{p} max discount", f"{p} discount ceiling"], "percent", "", [10, 15, 20, 25, 30], "pricing", "tier"),
            _e(f"{k}_sla", f"{p} uptime SLA", [f"{p} availability SLA", f"{p} uptime commitment"], "percent", "", [99.5, 99.9, 99.95, 99.99], "pricing", "tier"),
            _e(f"{k}_refund", f"{p} refund window", [f"{p} refund period", f"{p} money-back window"], "duration", "day", [14, 30, 60], "pricing", "tier"),
            _e(f"{k}_support", f"{p} support response target", [f"{p} support response time", f"{p} first response time"], "duration", "hour", [4, 8, 24, 48], "pricing", "tier"),
        ]
    return cat


SERVICE_NAMES = [
    "payments-api", "ledger-core", "ledger-v1", "billing-gateway", "legacy-billing-api", "auth-svc", "identity-gateway",
    "search-indexer", "notify-hub", "sms-relay", "fraud-scorer", "risk-engine-v2", "invoice-renderer", "pdf-worker",
    "catalog-api", "pricing-engine", "quote-builder", "export-batch", "report-runner", "events-bus", "kafka-bridge",
    "user-profile", "session-store", "geo-lookup", "tax-calc", "tax-calc-v1", "webhook-relay", "audit-sink",
    "feature-flags", "config-store",
]
TEAMS = ["Payments Platform", "Checkout", "Identity", "Data Platform", "Core Infra", "Risk", "Growth", "Billing"]


def build_services(rng: random.Random) -> list[ServiceSpec]:
    out = [ServiceSpec(n, rng.choice(TEAMS)) for n in SERVICE_NAMES]
    by = {s.name: s for s in out}
    fates = [("ledger-v1", "retired", "ledger-core"), ("legacy-billing-api", "retired", "billing-gateway"),
             ("auth-svc", "renamed", "identity-gateway"), ("sms-relay", "retired", "notify-hub"),
             ("pdf-worker", "retired", "invoice-renderer"), ("export-batch", "retired", "report-runner"),
             ("kafka-bridge", "retired", "events-bus"), ("tax-calc-v1", "retired", "tax-calc"),
             ("risk-engine-v2", "renamed", "fraud-scorer"), ("session-store", "renamed", "user-profile"),
             ("geo-lookup", "retired", "catalog-api"), ("config-store", "renamed", "feature-flags"),
             ("quote-builder", "retired", "pricing-engine"), ("webhook-relay", "renamed", "events-bus"),
             ("audit-sink", "retired", "events-bus")]
    for name, fate, repl in fates:
        s = by[name]
        s.fate, s.replacement = fate, repl
        s.retired_on = f"2025-{rng.randint(1, 9):02d}-{rng.randint(1, 28):02d}"
    return out


# --------------------------------------------------------------------- render

def _num(v: float) -> str:
    if float(v).is_integer():
        n = int(v)
        return f"{n:,}" if n >= 1000 else str(n)
    return f"{v:.2f}"


def render_value(spec: EntitySpec, v: float, rng: random.Random) -> str:
    """A random surface form; all forms of one value normalise identically."""
    if spec.kind == "money":
        rate = {"day": ["per day", "a day", "daily"], "night": ["per night", "a night", "nightly"],
                "month": ["per month", "a month", "monthly"], "year": ["per year", "annually", "a year"],
                "mile": ["per mile", "a mile"], "seat-month": ["per seat per month", "per user per month"], "": [""]}[spec.unit]
        r = rng.choice(rate)
        n = _num(v)
        form = rng.choice(["$", "USD ", "post-USD", "post-dollars"])
        if form == "$":
            s = f"${n}"
        elif form == "USD ":
            s = f"USD {n}"
        elif form == "post-USD":
            s = f"{n} USD"
        else:
            s = f"{n} dollars"
        return f"{s} {r}".strip()
    if spec.kind == "percent":
        return rng.choice([f"{_num(v)}%", f"{_num(v)} percent"])
    if spec.kind == "count":
        return f"{_num(v) if rng.random() < .5 else str(int(v))} {spec.unit} {spec.rate}"
    # duration with equivalent-unit paraphrases
    n = int(v) if float(v).is_integer() else v
    unit = spec.unit
    options = [(n, unit)]
    if unit == "year":
        options.append((n * 12, "month"))
    if unit == "week":
        options.append((n * 7, "day"))
    if unit == "hour" and n % 24 == 0:
        options.append((n // 24, "day"))
    if unit == "minute" and n % 60 == 0:
        options.append((n // 60, "hour"))
    q, u = rng.choice(options)
    word = _WORDS.get(q) if isinstance(q, int) and rng.random() < 0.3 else None
    qty = word or _num(q)
    plural = "" if q == 1 else "s"
    s = f"{qty} {u}{plural}"
    if spec.rate:
        s += " " + rng.choice([spec.rate, "annually"] if spec.rate == "per year" else [spec.rate])
    return s


REGION_PHRASES = {
    "US": ["employees in the United States", "US employees", "US-based employees"],
    "EU": ["employees in the EU", "EU-based employees", "employees in Europe"],
    "UK": ["employees in the UK", "UK employees"],
    "APAC": ["employees in APAC", "APAC employees"],
    "IN": ["employees in India", "India-based staff"],
    "LATAM": ["employees in LATAM", "LATAM employees"],
}


def scope_lead(scope: dict[str, str], rng: random.Random) -> str:
    """Leading clause that expresses `scope`, e.g. 'For full-time employees in the EU, '."""
    if not scope:
        return ""
    parts = []
    if "region" in scope and "employment" in scope:
        names = {"US": "the United States", "EU": "the EU", "UK": "the UK", "APAC": "APAC", "IN": "India", "LATAM": "LATAM"}
        return f"For full-time employees in {names[scope['region']]}, "
    if "region" in scope and "tier" not in scope and "environment" not in scope:
        return f"For {rng.choice(REGION_PHRASES[scope['region']])}, "
    if "tier" in scope:
        parts.append(f"On the {scope['tier'].capitalize()} tier")
    if "environment" in scope:
        parts.append(f"In {scope['environment']}")
    if "region" in scope:
        parts.append({"EU": "for EU customers", "US": "for US customers"}.get(scope["region"], f"in {scope['region']}"))
    return " ".join(parts) + ", "


def render_statement(spec: EntitySpec, alias: str, value_text: str, scope: dict[str, str], rng: random.Random,
                     precedence: bool = False) -> str:
    lead = scope_lead(scope, rng)
    tail = ", which overrides the general rule" if precedence else ""
    if spec.verb_form and not scope and rng.random() < 0.5:
        return f"{spec.verb_form} {value_text}{tail}."
    templates = [
        "{lead}the {s} is {v}{t}.",
        "{lead}the {s} is set at {v}{t}.",
    ]
    if spec.kind in ("money", "percent", "count") and spec.id.endswith(("cap", "discount", "limit", "threshold")):
        templates.append("{lead}the {s} must not exceed {v}{t}.")
    if spec.domain == "hr" and not lead and spec.kind in ("money", "duration"):
        templates.append("Employees receive a {s} of {v}{t}.")
    tpl = rng.choice(templates)
    s = tpl.format(lead=lead, s=alias, v=value_text, t=tail)
    return s[0].upper() + s[1:]


FILLER = {
    "policy": ["This policy applies to all regular operations of the company.",
               "Managers are responsible for communicating these rules to their teams.",
               "Questions about this policy should go to the policy owner.",
               "Exceptions must be documented in the request system.",
               "The policy was discussed at the quarterly review, which lasted 45 minutes."],
    "runbook": ["Follow the steps below in order.", "Escalate to the incident commander if a step fails.",
                "Record every action in the incident channel.", "Approximately 40 engineers are on the rotation."],
    "pricing": ["Prices exclude applicable taxes.", "Contact Sales Ops for custom terms.",
                "Annual contracts renew automatically unless cancelled."],
    "architecture": ["This note describes the current production topology.",
                     "Diagrams are maintained in the architecture repository.",
                     "Changes require review by the architecture board."],
    "meeting": ["Attendees reviewed the open items from the last meeting.", "Action items are tracked in the project board.",
                "The meeting ran for 30 minutes and covered three topics."],
}
SECTIONS = {
    "policy": ["Scope", "Allowances", "Limits", "Exceptions"],
    "runbook": ["Overview", "Procedure", "Escalation"],
    "pricing": ["Plans", "Discounts", "Terms"],
    "architecture": ["Components", "Dependencies", "Ownership"],
    "meeting": ["Decisions", "Follow-ups"],
}
FOOTER = "The help desk response time is 24 hours."
LEGACY_FOOTER = "The help desk response time is 48 hours."
