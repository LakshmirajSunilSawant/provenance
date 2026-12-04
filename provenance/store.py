"""SQLite persistence.

Objects are stored as JSON documents keyed by (kind, id), which keeps the
schema aligned with the PRD data model while staying dependency-free. The
decision log and the audit log are separate tables with triggers that make
them append-only: an UPDATE or DELETE raises, so the guarantee is enforced by
the database, not by convention.

Both logs are also hash-chained: each row stores sha256(previous row's hash +
the row's canonical JSON). `verify_chain` recomputes the chain, so an edit or
deletion made by someone who bypassed the triggers (a database superuser can
drop them) shows up as the first row whose hash no longer matches. That makes
tampering detectable, not impossible: to rule out a rewrite of the whole
chain, copy `chain_head` somewhere the database administrator cannot write,
such as a log shipper or a nightly signed export.

Limits of this layout: objects are JSON documents keyed by (kind, id) and the
engine works on an in-memory copy, so one process owns a database at a time
(see `acquire_writer_lease`). The same layout maps 1:1 onto PostgreSQL (JSONB).
"""
from __future__ import annotations

import hashlib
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
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""

CHAINED = ("decisions", "audit_log")
GENESIS = "0" * 64


def chain_hash(prev: str, row: dict) -> str:
    return hashlib.sha256((prev + json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)).encode()).hexdigest()


class _Chain:
    """Hash chaining shared by both stores. Subclasses provide _q (query) and _cols (column names)."""

    def _init_chain(self) -> None:
        self._heads = {}
        for t in CHAINED:
            if "hash" not in self._cols(t):
                self._add_hash_columns(t)
            row = self._q(f"SELECT hash FROM {t} WHERE hash IS NOT NULL ORDER BY seq DESC LIMIT 1").fetchone()
            self._heads[t] = row[0] if row else GENESIS

    def _link(self, table: str, row: dict) -> tuple[str, str]:
        prev = self._heads[table]
        h = chain_hash(prev, row)
        self._heads[table] = h
        return prev, h

    def chain_head(self, table: str = "audit_log") -> str:
        return self._heads[table]

    def verify_chain(self, table: str = "audit_log") -> dict:
        """Recompute the chain. Rows written before chaining existed (no hash) are counted, not checked."""
        with self._lock:
            rows = list(self._q(f"SELECT seq, {self._row_cols(table)}, prev_hash, hash FROM {table} ORDER BY seq"))
        prev, legacy, checked = GENESIS, 0, 0
        for r in rows:
            seq, values, prev_hash, h = r[0], r[1:-2], r[-2], r[-1]
            if h is None:
                legacy += 1
                continue
            row = self._row_dict(table, values)
            if prev_hash != prev or chain_hash(prev, row) != h:
                return {"table": table, "ok": False, "rows": len(rows), "checked": checked, "legacy_unchained": legacy,
                        "first_bad_seq": seq, "head": self._heads[table]}
            prev, checked = h, checked + 1
        return {"table": table, "ok": True, "rows": len(rows), "checked": checked, "legacy_unchained": legacy,
                "first_bad_seq": None, "head": prev}

    @staticmethod
    def _row_cols(table: str) -> str:
        return "id, conflict_id, body, created_at" if table == "decisions" else "actor, action, body, created_at"

    def _row_dict(self, table: str, values) -> dict:
        body = values[2] if isinstance(values[2], dict) else json.loads(values[2])
        if table == "decisions":
            return {"id": values[0], "conflict_id": values[1], "body": body, "created_at": values[3]}
        return {"actor": values[0], "action": values[1], "body": body, "created_at": values[3]}



class Store(_Chain):
    def __init__(self, path: str = ":memory:"):
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._batch = 0
        self._lease = None
        self._init_chain()

    def _q(self, sql: str, args=()):
        return self.db.execute(sql, args)

    def _cols(self, table: str) -> set[str]:
        return {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}

    def _add_hash_columns(self, table: str) -> None:
        self.db.execute(f"ALTER TABLE {table} ADD COLUMN prev_hash TEXT")
        self.db.execute(f"ALTER TABLE {table} ADD COLUMN hash TEXT")
        self.db.commit()

    def acquire_writer_lease(self) -> None:
        """One process per database file: a second server on the same file would keep its own
        in-memory copy and overwrite the first one's writes. Holds an OS file lock until exit."""
        if self.path == ":memory:" or self._lease is not None:
            return
        import os
        f = open(self.path + ".lock", "a+")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise RuntimeError(f"another Provenance process is using {self.path}; run one server per database")
        self._lease = f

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
            row = {"id": body["id"], "conflict_id": body["conflict_id"], "body": json.loads(json.dumps(body)),
                   "created_at": body["created_at"]}
            prev, h = self._link("decisions", row)
            self.db.execute("INSERT INTO decisions(id,conflict_id,body,created_at,prev_hash,hash) VALUES (?,?,?,?,?,?)",
                            (body["id"], body["conflict_id"], json.dumps(body), body["created_at"], prev, h))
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
            row = {"actor": actor, "action": action, "body": json.loads(json.dumps(body)), "created_at": created_at}
            prev, h = self._link("audit_log", row)
            self.db.execute("INSERT INTO audit_log(actor,action,body,created_at,prev_hash,hash) VALUES (?,?,?,?,?,?)",
                            (actor, action, json.dumps(body), created_at, prev, h))
            self.db.commit()   # audit rows are committed at once, even inside an ingest batch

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
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS decisions_append_only ON decisions;
CREATE TRIGGER decisions_append_only BEFORE UPDATE OR DELETE ON decisions
    FOR EACH ROW EXECUTE FUNCTION provenance_append_only();
CREATE TABLE IF NOT EXISTS events (seq BIGSERIAL PRIMARY KEY, type TEXT NOT NULL, body JSONB NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log (seq BIGSERIAL PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
                                      body JSONB NOT NULL, created_at TEXT NOT NULL);
DROP TRIGGER IF EXISTS audit_append_only ON audit_log;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION provenance_append_only();
"""


class PostgresStore(_Chain):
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
        self._schema = schema or "public"
        self._init_chain()
        self.db.commit()

    def _q(self, sql: str, args=()):
        return self.db.execute(sql, args)

    def _cols(self, table: str) -> set[str]:
        rows = self.db.execute("SELECT column_name FROM information_schema.columns WHERE table_name=%s AND table_schema=current_schema()",
                               (table,))
        return {r[0] for r in rows}

    def _add_hash_columns(self, table: str) -> None:
        self.db.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS prev_hash TEXT, ADD COLUMN IF NOT EXISTS hash TEXT")
        self.db.commit()

    def acquire_writer_lease(self) -> None:
        """One process per database schema. The engine works on an in-memory copy, so a second
        server would overwrite the first one's writes. A session-level advisory lock is held for
        as long as this connection lives and is released by Postgres if the process dies."""
        got = self.db.execute("SELECT pg_try_advisory_lock(hashtext(%s))", ("provenance:" + self._schema,)).fetchone()[0]
        self.db.commit()
        if not got:
            raise RuntimeError(f"another Provenance process is using schema '{self._schema}'; run one server per database")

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
            row = {"id": body["id"], "conflict_id": body["conflict_id"], "body": json.loads(json.dumps(body)),
                   "created_at": body["created_at"]}
            prev, h = self._link("decisions", row)
            self.db.execute("INSERT INTO decisions(id,conflict_id,body,created_at,prev_hash,hash) VALUES (%s,%s,%s,%s,%s,%s)",
                            (body["id"], body["conflict_id"], self._Jsonb(body), body["created_at"], prev, h))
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
            row = {"actor": actor, "action": action, "body": json.loads(json.dumps(body)), "created_at": created_at}
            prev, h = self._link("audit_log", row)
            self.db.execute("INSERT INTO audit_log(actor,action,body,created_at,prev_hash,hash) VALUES (%s,%s,%s,%s,%s,%s)",
                            (actor, action, self._Jsonb(body), created_at, prev, h))
            self.db.commit()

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
