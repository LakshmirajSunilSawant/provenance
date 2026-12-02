"""SQLite persistence.

Objects are stored as JSON documents keyed by (kind, id), which keeps the
schema aligned with the PRD data model while staying dependency-free. The
decision log is a separate table with triggers that make it append-only: an
UPDATE or DELETE raises, so the audit guarantee is enforced by the database,
not by convention. The same layout maps 1:1 onto PostgreSQL (JSONB + rules).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS objects (
    kind TEXT NOT NULL,
    id   TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS decisions (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    id          TEXT UNIQUE NOT NULL,
    conflict_id TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS decisions_no_update BEFORE UPDATE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_delete BEFORE DELETE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions are append-only'); END;
CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    type       TEXT NOT NULL,
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    actor      TEXT NOT NULL,
    action     TEXT NOT NULL,
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._batch = 0

    # -- generic objects ---------------------------------------------------
    def put(self, kind: str, id_: str, body: dict) -> None:
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO objects(kind,id,body) VALUES (?,?,?)", (kind, id_, json.dumps(body)))
            self._maybe_commit()

    def put_many(self, kind: str, rows: Iterable[tuple[str, dict]]) -> None:
        with self._lock:
            self.db.executemany("INSERT OR REPLACE INTO objects(kind,id,body) VALUES (?,?,?)",
                                ((kind, i, json.dumps(b)) for i, b in rows))
            self._maybe_commit()

    def all(self, kind: str) -> list[dict]:
        with self._lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT body FROM objects WHERE kind=?", (kind,))]

    def items(self, kind: str) -> list[tuple[str, Any]]:
        with self._lock:
            return [(i, json.loads(b)) for i, b in self.db.execute("SELECT id, body FROM objects WHERE kind=?", (kind,))]

    def count(self, kind: str) -> int:
        with self._lock:
            return int(self.db.execute("SELECT COUNT(*) FROM objects WHERE kind=?", (kind,)).fetchone()[0])

    # -- append-only logs --------------------------------------------------
    def append_decision(self, body: dict) -> None:
        with self._lock:
            self.db.execute("INSERT INTO decisions(id,conflict_id,body,created_at) VALUES (?,?,?,?)",
                            (body["id"], body["conflict_id"], json.dumps(body), body["created_at"]))
            self.db.commit()

    def decisions(self) -> list[dict]:
        with self._lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT body FROM decisions ORDER BY seq")]

    def append_event(self, type_: str, body: dict, created_at: str) -> int:
        with self._lock:
            cur = self.db.execute("INSERT INTO events(type,body,created_at) VALUES (?,?,?)", (type_, json.dumps(body), created_at))
            self._maybe_commit()
            return int(cur.lastrowid)

    def events(self, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT seq,type,body,created_at FROM events WHERE seq>? ORDER BY seq LIMIT ?", (after, limit))
            return [{"seq": s, "type": t, "data": json.loads(b), "created_at": c} for s, t, b, c in rows]

    def audit(self, actor: str, action: str, body: dict, created_at: str) -> None:
        with self._lock:
            self.db.execute("INSERT INTO audit_log(actor,action,body,created_at) VALUES (?,?,?,?)", (actor, action, json.dumps(body), created_at))
            self._maybe_commit()

    def audit_entries(self) -> list[dict]:
        with self._lock:
            return [{"actor": a, "action": ac, "data": json.loads(b), "created_at": c}
                    for a, ac, b, c in self.db.execute("SELECT actor,action,body,created_at FROM audit_log ORDER BY seq")]

    # -- transactions ------------------------------------------------------
    def begin_batch(self) -> None:
        self._batch += 1

    def end_batch(self) -> None:
        self._batch = max(0, self._batch - 1)
        if not self._batch:
            with self._lock:
                self.db.commit()

    def _maybe_commit(self) -> None:
        if not self._batch:
            self.db.commit()


PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS objects (kind TEXT NOT NULL, id TEXT NOT NULL, body JSONB NOT NULL, PRIMARY KEY (kind, id));
CREATE TABLE IF NOT EXISTS decisions (seq BIGSERIAL PRIMARY KEY, id TEXT UNIQUE NOT NULL, conflict_id TEXT NOT NULL,
                                      body JSONB NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS decisions_conflict ON decisions(conflict_id);
CREATE OR REPLACE FUNCTION provenance_append_only() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'decisions are append-only'; END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS decisions_append_only ON decisions;
CREATE TRIGGER decisions_append_only BEFORE UPDATE OR DELETE ON decisions
    FOR EACH ROW EXECUTE FUNCTION provenance_append_only();
CREATE TABLE IF NOT EXISTS events (seq BIGSERIAL PRIMARY KEY, type TEXT NOT NULL, body JSONB NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log (seq BIGSERIAL PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
                                      body JSONB NOT NULL, created_at TEXT NOT NULL);
"""


class PostgresStore:
    """Same interface as Store, on PostgreSQL (JSONB, BIGSERIAL, trigger-enforced append-only)."""

    def __init__(self, dsn: str, schema: str | None = None):
        import psycopg
        from psycopg.types.json import Jsonb

        self._Jsonb = Jsonb
        self.path = dsn
        self._lock = threading.RLock()
        self.db = psycopg.connect(dsn, autocommit=False)
        if schema:
            self.db.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            self.db.execute(f'SET search_path TO "{schema}"')
        self.db.execute(PG_SCHEMA)
        self.db.commit()
        self._batch = 0

    def put(self, kind: str, id_: str, body: dict) -> None:
        with self._lock:
            self.db.execute("INSERT INTO objects(kind,id,body) VALUES (%s,%s,%s) ON CONFLICT (kind,id) DO UPDATE SET body=EXCLUDED.body",
                            (kind, id_, self._Jsonb(body)))
            self._maybe_commit()

    def put_many(self, kind: str, rows: Iterable[tuple[str, dict]]) -> None:
        rows = list(rows)
        if not rows:
            return
        with self._lock, self.db.cursor() as cur:
            cur.executemany("INSERT INTO objects(kind,id,body) VALUES (%s,%s,%s) ON CONFLICT (kind,id) DO UPDATE SET body=EXCLUDED.body",
                            [(kind, i, self._Jsonb(b)) for i, b in rows])
            self._maybe_commit()

    def all(self, kind: str) -> list[dict]:
        with self._lock:
            return [r[0] for r in self.db.execute("SELECT body FROM objects WHERE kind=%s", (kind,))]

    def items(self, kind: str) -> list[tuple[str, Any]]:
        with self._lock:
            return [(i, b) for i, b in self.db.execute("SELECT id, body FROM objects WHERE kind=%s", (kind,))]

    def count(self, kind: str) -> int:
        with self._lock:
            return int(self.db.execute("SELECT COUNT(*) FROM objects WHERE kind=%s", (kind,)).fetchone()[0])

    def append_decision(self, body: dict) -> None:
        with self._lock:
            self.db.execute("INSERT INTO decisions(id,conflict_id,body,created_at) VALUES (%s,%s,%s,%s)",
                            (body["id"], body["conflict_id"], self._Jsonb(body), body["created_at"]))
            self.db.commit()

    def decisions(self) -> list[dict]:
        with self._lock:
            return [r[0] for r in self.db.execute("SELECT body FROM decisions ORDER BY seq")]

    def append_event(self, type_: str, body: dict, created_at: str) -> int:
        with self._lock:
            row = self.db.execute("INSERT INTO events(type,body,created_at) VALUES (%s,%s,%s) RETURNING seq",
                                  (type_, self._Jsonb(body), created_at)).fetchone()
            self._maybe_commit()
            return int(row[0])

    def events(self, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT seq,type,body,created_at FROM events WHERE seq>%s ORDER BY seq LIMIT %s", (after, limit))
            return [{"seq": s, "type": t, "data": b, "created_at": c} for s, t, b, c in rows]

    def audit(self, actor: str, action: str, body: dict, created_at: str) -> None:
        with self._lock:
            self.db.execute("INSERT INTO audit_log(actor,action,body,created_at) VALUES (%s,%s,%s,%s)",
                            (actor, action, self._Jsonb(body), created_at))
            self._maybe_commit()

    def audit_entries(self) -> list[dict]:
        with self._lock:
            return [{"actor": a, "action": ac, "data": b, "created_at": c}
                    for a, ac, b, c in self.db.execute("SELECT actor,action,body,created_at FROM audit_log ORDER BY seq")]

    def begin_batch(self) -> None:
        self._batch += 1

    def end_batch(self) -> None:
        self._batch = max(0, self._batch - 1)
        if not self._batch:
            with self._lock:
                self.db.commit()

    def _maybe_commit(self) -> None:
        if not self._batch:
            self.db.commit()


def open_store(url: str = ":memory:"):
    """sqlite path / ':memory:' -> Store; postgresql://... -> PostgresStore."""
    if url.startswith(("postgres://", "postgresql://")):
        schema = None
        if "#schema=" in url:
            url, schema = url.split("#schema=", 1)
        return PostgresStore(url, schema)
    return Store(url)
