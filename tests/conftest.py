import os
from datetime import date

os.environ["PROVENANCE_NO_DOTENV"] = "1"   # never load real credentials from .env, here or in CLI subprocesses

import pytest

from provenance.models import Entity, Source, User
from provenance.pipeline import Engine, PipelineOptions

TRAVEL_2026 = """# Travel Policy 2026

## 4.2 Meals

For employees in the EU, the international travel meal allowance is $75 per day.
The hotel nightly rate cap is $250 per night.

## 5 Hardware

The laptop refresh cycle is 3 years.
"""

HANDBOOK = """# Employee Handbook

## Travel

For EU-based employees, the international meal per diem is USD 60 daily.
For US employees, the international travel meal allowance is $90 per day.

## Equipment

The laptop refresh cycle is 4 years.
"""

TRAVEL_FAQ = """# Travel FAQ

## Meals

For employees in the EU, the international travel meal allowance is 75 dollars a day.
The laptop refresh cycle is 36 months.
"""

RUNBOOK = """# Ledger Runbook

## Procedure

If reconciliation fails, restart `ledger-v1` from the ops console.
Previously, jobs ran on `old-batch` before the migration.
"""

ARCH = """# Ledger Architecture

## Components

`ledger-v1` was retired on 2025-03-01 and replaced by `ledger-core`.
`old-batch` was retired on 2024-01-01 and replaced by `ledger-core`.
`ledger-core` is owned by the Payments Platform team.
"""

COMP = """# Compensation Guidelines 2026

## Hardware

The laptop refresh cycle is 2 years.
"""


def make_engine(**opts) -> Engine:
    eng = Engine(options=PipelineOptions(**opts), today=date(2026, 12, 1))
    for u in [
        User("alice", "Alice Owner", ["all-staff", "people-ops"], ["owner"], "People Ops"),
        User("bob", "Bob Owner", ["all-staff", "it"], ["owner"], "IT"),
        User("carol", "Carol SRE", ["all-staff", "sre"], ["owner"], "SRE"),
        User("dana", "Dana Comp", ["comp"], ["owner"], "Total Rewards"),
        User("admin", "Ada Admin", ["all-staff"], ["admin"], "Platform"),
        User("auditor", "Aud Itor", ["all-staff"], ["auditor"], "Audit"),
        User("emp", "Eve Employee", ["all-staff"], ["employee"], "Sales"),
    ]:
        eng.add_user(u)
    eng.seed_entities([
        Entity("meal", "international travel meal allowance", "attribute", ["international meal per diem"]),
        Entity("hotel", "hotel nightly rate cap", "attribute", []),
        Entity("laptop", "laptop refresh cycle", "attribute", []),
        Entity("ledger-v1", "ledger-v1", "service", []), Entity("ledger-core", "ledger-core", "service", []),
        Entity("old-batch", "old-batch", "service", []),
    ], {"meal": "amount", "hotel": "amount", "laptop": "duration", "ledger-v1": "service", "ledger-core": "service",
        "old-batch": "service"})
    srcs = [
        Source("travel", "Travel Policy 2026", "policy", "People Ops", ["alice"], ["all-staff"], "hr", 365, "2026-01-15"),
        Source("handbook", "Employee Handbook", "policy", "IT", ["bob"], ["all-staff"], "hr", 180, "2024-01-10"),
        Source("faq", "Travel FAQ", "policy", "People Ops", ["alice"], ["all-staff"], "general", 365, "2026-02-01"),
        Source("runbook", "Ledger Runbook", "runbook", "SRE", ["carol"], ["all-staff"], "general", 365, "2025-05-01"),
        Source("arch", "Ledger Architecture", "architecture", "SRE", ["carol"], ["all-staff"], "general", 365, "2025-06-01"),
        Source("comp", "Compensation Guidelines 2026", "policy", "Total Rewards", ["dana"], ["comp"], "hr", 365, "2026-03-01"),
    ]
    for s in srcs:
        eng.add_source(s)
    return eng


def load_all(eng: Engine) -> Engine:
    eng.ingest("handbook", HANDBOOK, "2024-01-10")
    eng.ingest("travel", TRAVEL_2026, "2026-01-15")
    eng.ingest("faq", TRAVEL_FAQ, "2026-02-01")
    eng.ingest("runbook", RUNBOOK, "2025-05-01")
    eng.ingest("arch", ARCH, "2025-06-01")
    eng.ingest("comp", COMP, "2026-03-01")
    return eng


@pytest.fixture
def engine() -> Engine:
    return load_all(make_engine())


def find(eng: Engine, entity: str, *values: str):
    """Open conflicts on `entity` whose sides carry exactly these raw values."""
    out = []
    for cf in eng.open_conflicts():
        if cf.entity_id != entity:
            continue
        vals = {eng.claims[cf.claim_a].value["raw"], eng.claims[cf.claim_b].value["raw"]}
        if not values or vals == set(values):
            out.append(cf)
    return out


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    from provenance.limits import LIMITER
    LIMITER.reset()
    yield
