"""SQL querying agent over read-only, allowlisted views.

Safety is enforced by the database layer, not by prompt wording:
  * SQLite: the connection is opened read-only (`mode=ro`) and an authorizer
    denies every action except SELECT and reads of allowlisted views (reads of
    base tables are allowed only from inside an allowlisted view).
  * PostgreSQL: each query runs in a READ ONLY transaction with a statement
    timeout, and must reference only allowlisted views.
A row limit applies to every query. Text-to-SQL uses the LLM when one is
configured, with template intents as the offline fallback.
"""
from __future__ import annotations

import random
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .telemetry import span

ALLOWED_VIEWS = {
    "v_headcount": "One row per employee: region (US, EU, UK, APAC, IN, LATAM), department, employment_type "
                   "(full-time, contractor, intern), hire_date (YYYY-MM-DD). No names or personal data.",
    "v_expenses": "One row per expense report: region, category (meals, hotel, travel, equipment, training), "
                  "amount_usd, submitted_on, days_to_submit.",
    "v_incidents": "One row per incident: service, severity (SEV1, SEV2, SEV3), opened_on, ack_minutes, resolved (0/1).",
}
ROW_LIMIT = 200
_VIEW_SOURCES = re.compile(r'(?i)\b(?:from|join)\s+([a-z_]\w*)')

_DENY_SQL = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|replace|grant|copy|call)\b", re.I)


def build_demo_warehouse(path: str | Path, seed: int = 7) -> Path:
    """A small analytics warehouse with base tables and allowlisted views."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.unlink()
    rng = random.Random(seed)
    db = sqlite3.connect(p)
    db.executescript("""
        CREATE TABLE employees (id INTEGER PRIMARY KEY, full_name TEXT, email TEXT, salary INTEGER,
                                region TEXT, department TEXT, employment_type TEXT, hire_date TEXT);
        CREATE TABLE expenses (id INTEGER PRIMARY KEY, employee_id INTEGER, region TEXT, category TEXT,
                               amount_usd REAL, submitted_on TEXT, days_to_submit INTEGER);
        CREATE TABLE incidents (id INTEGER PRIMARY KEY, service TEXT, severity TEXT, opened_on TEXT,
                                ack_minutes INTEGER, resolved INTEGER);
        CREATE VIEW v_headcount AS SELECT region, department, employment_type, hire_date FROM employees;
        CREATE VIEW v_expenses AS SELECT region, category, amount_usd, submitted_on, days_to_submit FROM expenses;
        CREATE VIEW v_incidents AS SELECT service, severity, opened_on, ack_minutes, resolved FROM incidents;
    """)
    regions = ["US", "EU", "UK", "APAC", "IN", "LATAM"]
    depts = ["Engineering", "Sales", "Support", "Finance", "People", "Marketing"]
    emps = []
    for i in range(1, 1201):
        emps.append((i, f"Employee {i}", f"employee{i}@example.com", rng.randint(60, 220) * 1000, rng.choice(regions),
                     rng.choice(depts), rng.choices(["full-time", "contractor", "intern"], [80, 15, 5])[0],
                     (date(2019, 1, 1) + timedelta(days=rng.randint(0, 2500))).isoformat()))
    db.executemany("INSERT INTO employees VALUES (?,?,?,?,?,?,?,?)", emps)
    cats = {"meals": (20, 120), "hotel": (120, 420), "travel": (80, 1800), "equipment": (50, 2500), "training": (100, 3000)}
    rows = []
    for i in range(1, 6001):
        cat = rng.choice(list(cats))
        lo, hi = cats[cat]
        e = rng.choice(emps)
        rows.append((i, e[0], e[4], cat, round(rng.uniform(lo, hi), 2),
                     (date(2025, 1, 1) + timedelta(days=rng.randint(0, 690))).isoformat(), rng.randint(1, 95)))
    db.executemany("INSERT INTO expenses VALUES (?,?,?,?,?,?,?)", rows)
    services = ["payments-api", "ledger-core", "billing-gateway", "identity-gateway", "search-indexer", "notify-hub"]
    inc = []
    for i in range(1, 901):
        sev = rng.choices(["SEV1", "SEV2", "SEV3"], [10, 30, 60])[0]
        base = {"SEV1": 12, "SEV2": 45, "SEV3": 180}[sev]
        inc.append((i, rng.choice(services), sev, (date(2025, 1, 1) + timedelta(days=rng.randint(0, 690))).isoformat(),
                    max(1, int(rng.gauss(base, base / 3))), int(rng.random() < 0.93)))
    db.executemany("INSERT INTO incidents VALUES (?,?,?,?,?,?)", inc)
    db.commit()
    db.close()
    return p


@dataclass
class SQLResult:
    question: str
    sql: str = ""
    params: list = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    method: str = ""          # llm | template
    error: str = ""
    summary: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.sql)


class ReadOnlySQL:
    """Executes SELECTs over allowlisted views only."""

    def __init__(self, dsn: str, views: dict[str, str] | None = None):
        self.dsn = dsn
        self.views = views or ALLOWED_VIEWS
        self.pg = dsn.startswith(("postgres://", "postgresql://"))
        self._bases: set[str] = set()

    def schema_text(self) -> str:
        return "\n".join(f"- {v}: {d}" for v, d in self.views.items())

    def _authorizer(self, action, arg1, arg2, dbname, inner):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            table = (arg1 or "").lower()
            if table in self.views or (inner or "").lower() in self.views:
                return sqlite3.SQLITE_OK
            # COUNT(*) over a flattened view reads the base table with no column:
            # allowed only for tables behind an allowlisted view (a row count, no data).
            if not arg2 and table in self._bases:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_DENY if (arg2 or "").lower() in ("load_extension", "readfile", "writefile") else sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def validate(self, sql: str) -> str:
        s = sql.strip().rstrip(";")
        if ";" in s:
            return "multiple statements are not allowed"
        if not re.match(r"^\s*(select|with)\b", s, re.I):
            return "only SELECT queries are allowed"
        if _DENY_SQL.search(s):
            return "write or DDL keywords are not allowed"
        refs = {m.lower() for m in re.findall(r"\b(?:from|join)\s+([A-Za-z_][\w.]*)", s, re.I)}
        bad = sorted(r for r in refs if r.split(".")[-1] not in self.views and not _is_cte(s, r))
        if bad:
            return f"not an allowlisted view: {', '.join(bad)}"
        return ""

    def run(self, sql: str, params: list | None = None) -> tuple[list[str], list[list]]:
        err = self.validate(sql)
        if err:
            raise PermissionError(err)
        sql = sql.strip().rstrip(";")
        wrapped = f"SELECT * FROM ({sql}) AS q LIMIT {ROW_LIMIT}"
        with span("sql.execute", backend="postgres" if self.pg else "sqlite"):
            if self.pg:
                import psycopg
                with psycopg.connect(self.dsn) as conn:
                    conn.execute("SET TRANSACTION READ ONLY")
                    conn.execute("SET LOCAL statement_timeout = 5000")
                    cur = conn.execute(wrapped.replace("?", "%s"), params or [])
                    cols = [d.name for d in cur.description]
                    return cols, [list(r) for r in cur.fetchall()]
            uri = f"file:{Path(self.dsn).as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            try:
                self._bases = set()
                for name, sql_text in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='view'"):
                    if name.lower() in self.views:
                        self._bases |= {t.lower() for t in _VIEW_SOURCES.findall(sql_text or '')}
                conn.set_authorizer(self._authorizer)
                cur = conn.execute(wrapped, params or [])
                cols = [d[0] for d in cur.description]
                return cols, [list(r) for r in cur.fetchall()]
            finally:
                conn.close()


def _is_cte(sql: str, name: str) -> bool:
    return bool(re.search(rf"\bwith\s+(?:recursive\s+)?(?:.*,\s*)?{re.escape(name)}\s+as\s*\(", sql, re.I | re.S))


_REGIONS = {"us": "US", "united states": "US", "eu": "EU", "europe": "EU", "uk": "UK", "apac": "APAC",
            "india": "IN", "latam": "LATAM"}
_CATS = ["meals", "hotel", "travel", "equipment", "training"]


def _region(q: str) -> str | None:
    for k, v in _REGIONS.items():
        if re.search(rf"\b{re.escape(k)}\b", q, re.I):
            return v
    return None


def template_sql(q: str) -> tuple[str, list] | None:
    """Offline text-to-SQL for common analytics intents."""
    ql = q.lower()
    reg = _region(q)
    where, params = [], []
    if reg:
        where.append("region = ?")
        params.append(reg)
    if re.search(r"\b(how many|headcount|number of) (employees|people|staff|contractors|interns)\b|\bheadcount\b", ql):
        et = "contractor" if "contractor" in ql else "intern" if "intern" in ql else None
        if et:
            where.append("employment_type = ?")
            params.append(et)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        if "by region" in ql or "per region" in ql:
            return f"SELECT region, COUNT(*) AS employees FROM v_headcount{w} GROUP BY region ORDER BY employees DESC", params
        return f"SELECT COUNT(*) AS employees FROM v_headcount{w}", params
    if re.search(r"\b(expense|spend|spent|expenses|reimburse)", ql):
        cat = next((c for c in _CATS if c.rstrip("s") in ql), None)
        if cat:
            where.append("category = ?")
            params.append(cat)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        if "days" in ql and ("submit" in ql or "late" in ql):
            return f"SELECT ROUND(AVG(days_to_submit), 1) AS avg_days_to_submit, MAX(days_to_submit) AS max_days FROM v_expenses{w}", params
        agg = "ROUND(AVG(amount_usd), 2) AS avg_amount_usd" if re.search(r"\b(average|avg|mean|typical)\b", ql) else "ROUND(SUM(amount_usd), 2) AS total_usd"
        return f"SELECT {agg}, COUNT(*) AS reports FROM v_expenses{w}", params
    if re.search(r"\b(incident|incidents|sev1|sev2|sev3|outage|ack|acknowledge)", ql):
        iw, ip = [], []
        sev = re.search(r"\bsev\s?([123])\b", ql)
        if sev:
            iw.append("severity = ?")
            ip.append(f"SEV{sev.group(1)}")
        svc = re.search(r"\b([a-z]+-[a-z0-9-]+)\b", ql)
        if svc:
            iw.append("service = ?")
            ip.append(svc.group(1))
        w = (" WHERE " + " AND ".join(iw)) if iw else ""
        return (f"SELECT COUNT(*) AS incidents, ROUND(AVG(ack_minutes), 1) AS avg_ack_minutes, "
                f"SUM(CASE WHEN resolved = 0 THEN 1 ELSE 0 END) AS unresolved FROM v_incidents{w}"), ip
    return None


class SQLAgent:
    def __init__(self, dsn: str, llm=None):
        self.db = ReadOnlySQL(dsn)
        self.llm = llm

    def answer(self, question: str) -> SQLResult:
        res = SQLResult(question)
        with span("agent.sql", llm=bool(self.llm)):
            if self.llm is not None:
                try:
                    from pydantic import BaseModel, Field

                    class Query(BaseModel):
                        sql: str = Field(description="one SQLite SELECT over the allowed views only")
                        answerable: bool

                    out = self.llm.structured(Query, [
                        ("system", "Write one read-only SQLite SELECT that answers the question using only these views:\n"
                                   + self.db.schema_text() + "\nIf the views cannot answer it, set answerable=false."),
                        ("human", question)])
                    if out.answerable:
                        res.sql, res.method = out.sql, "llm"
                except Exception as e:  # fall back to templates on any model failure
                    res.error = f"llm text-to-sql unavailable: {type(e).__name__}"
            if not res.sql:
                t = template_sql(question)
                if t:
                    res.sql, res.params, res.method, res.error = t[0], t[1], "template", ""
            if not res.sql:
                res.error = res.error or "question is not answerable from the allowlisted views"
                return res
            try:
                res.columns, res.rows = self.db.run(res.sql, res.params)
            except Exception as e:
                res.error = f"{type(e).__name__}: {e}"
                return res
            res.summary = summarize(res)
        return res


def summarize(r: SQLResult) -> str:
    if not r.rows:
        return "The query returned no rows."
    if len(r.rows) == 1:
        parts = [f"{c.replace('_', ' ')} = {_fmt(v)}" for c, v in zip(r.columns, r.rows[0])]
        return "From the analytics warehouse: " + ", ".join(parts) + "."
    head = "; ".join(", ".join(f"{c}={_fmt(v)}" for c, v in zip(r.columns, row)) for row in r.rows[:6])
    more = f" ({len(r.rows)} rows)" if len(r.rows) > 6 else ""
    return f"From the analytics warehouse: {head}{more}."


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    return f"{v:,}" if isinstance(v, int) else str(v)
