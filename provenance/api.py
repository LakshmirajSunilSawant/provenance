"""HTTP API (/v1) and the web UI.

Auth: see provenance/auth.py. PROVENANCE_AUTH=proxy trusts the verified email a
sign-in proxy forwards; the default, dev, lets `Authorization: Bearer <user-id>`
pick any user and is only for local use and the synthetic demo.

Concurrency: the engine is shared state. Endpoints that only read it are wrapped
in @reads (shared lock); endpoints that change it in @writes (exclusive lock).
"""
from __future__ import annotations

import csv
import functools
import io
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import auth
from .access import GrantError, can_read, check_grant
from .limits import LIMITER, RateLimited
from .concurrency import RWLock
from .benchmark.evaluate import evaluate
from .benchmark.generator import generate
from .benchmark.loader import build_engine
from .models import OPEN_STATES, Action, Source, SuppressionRule, User
from .pipeline import Engine, Forbidden, OwnerRequired
from .qa import Answerer, Retriever
from .webhooks import Dispatcher, Subscription

WEB = Path(__file__).parent / "web"


class State:
    def __init__(self):
        self.lock = RWLock()
        self.engine: Engine | None = None
        self.answerer: Answerer | None = None
        self.quality: dict | None = None
        self.case: dict | None = None
        self.dispatcher: Dispatcher | None = None
        self.agent = None
        self.worker = None
        self.snapshots = None
        self.suggester = None
        self.restored = False
        self.lease = None

    def load_demo(self, seed: int = 7, evaluate_now: bool = True) -> None:
        from .platform.agent import Agent
        from .platform.config import settings
        from .platform.sql_agent import build_demo_warehouse
        from .platform.telemetry import setup
        with self.lock:
            setup()
            s = settings()
            if os.environ.get("PROVENANCE_SINGLE_WRITER", "1") == "1" and s.db != ":memory:" and self.lease is None:
                # The engine is an in-memory copy of the database: two servers on one database would
                # silently overwrite each other. Take the lease before reading or writing anything, and
                # keep this connection open for as long as the process runs (it holds the lock).
                from .store import open_store
                self.lease = open_store(s.db)
                self.lease.acquire_writer_lease()
            self.case = generate(seed)
            self.engine = self._restore(s)
            if self.engine is None:
                self.engine, _ = build_engine(self.case, db_path=s.db, extractor=self._extractor(s))
            directory = os.environ.get("PROVENANCE_USER_DIRECTORY")
            if directory:   # the real people, for proxy sign-in; re-read on every start, so edits apply on restart
                for u in auth.load_directory(directory):
                    old = self.engine.users.get(u.id)
                    if old is not None:
                        u.digest = old.digest   # keep the person's own preference
                    self.engine.add_user(u)
            self.answerer = Answerer(self.engine, Retriever(self.engine, settings=s))
            self._canonicalization(s)
            from .ingest.snapshots import SnapshotStore
            from .ingest.worker import IngestionWorker
            from .resolutions import Suggester
            self.snapshots = SnapshotStore(s.snapshots) if s.snapshots else None
            self.worker = IngestionWorker(self.engine, self.lock, on_batch=self.answerer.retriever.build, snapshots=self.snapshots)
            from .platform.llm import get_llm
            self.suggester = Suggester(self.engine, get_llm("judge", s))
            self.dispatcher = Dispatcher(self.engine.store)
            wh = s.warehouse or str(build_demo_warehouse(Path("data") / "warehouse.db"))
            self.agent = Agent(self.engine, self.answerer, s, warehouse=wh)
            if evaluate_now:
                self.quality = evaluate(self.case, ablations=True)


    def _canonicalization(self, s):
        """PROVENANCE_CANONICALIZATION: lexical (default) | embeddings | llm | embeddings+llm (applies to new documents)."""
        mode = s.canonicalization
        emb = tie = None
        if "embeddings" in mode:
            enc = getattr(self.answerer.retriever, "encoder", None)
            if enc is not None and hasattr(enc, "encode"):
                emb = enc.encode
        if "llm" in mode:
            from .platform.llm import get_llm
            tie = get_llm("judge", s)
        self.engine.configure_canonicalization(emb, tie)

    def _extractor(self, s):
        if s.extractor == "rules":
            return None
        from .extract import make_extractor
        return make_extractor(s.extractor)

    def _restore(self, s):
        """Hot start: rebuild from the database when it already holds a corpus (PROVENANCE_RESTORE=0 disables)."""
        if not s.restore or s.db == ":memory:":
            return None
        from .store import open_store
        try:
            st = open_store(s.db)
            has = st.count("source") > 0
            st.db.close()
        except Exception:
            return None
        if not has:
            return None
        self.restored = True
        return Engine.restore(s.db, extractor=self._extractor(s))


STATE = State()


def _ensure_loaded() -> None:
    if STATE.engine is None:   # load outside any read lock: loading takes the write lock
        eng()


def reads(fn):
    """Run the endpoint under the shared lock: many readers at once, never alongside a writer."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        _ensure_loaded()
        with STATE.lock.read():
            return fn(*a, **k)
    return wrapper


def writes(fn):
    """Run the endpoint under the exclusive lock."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        _ensure_loaded()
        with STATE.lock:
            return fn(*a, **k)
    return wrapper


@asynccontextmanager
async def lifespan(_app: FastAPI):
    problems = auth.check_config()
    if problems:   # fail at start, not on the first request
        raise RuntimeError("authentication is misconfigured: " + "; ".join(problems))
    if STATE.engine is None:
        STATE.load_demo(int(os.environ.get("PROVENANCE_SEED", "7")),
                        evaluate_now=os.environ.get("PROVENANCE_EVAL_ON_START", "1") == "1")
    yield


app = FastAPI(title="Provenance", version="1.0.0", lifespan=lifespan,
              description="Finds where company knowledge disagrees with itself and routes each conflict to its owners.")


# ----------------------------------------------------------------------- public demo mode
# PROVENANCE_DEMO_MODE=1 is for a public deployment of the synthetic corpus. Development auth
# lets any visitor act as any user, so routes that touch the server (filesystem connectors,
# uploads, outbound webhooks), burn CPU (benchmark runs) or change configuration are refused.
# Decisions, suppression rules, feedback and Q&A stay on: they are the demo, and the data is synthetic.
DEMO_BLOCKED: tuple[tuple[str, str], ...] = (
    ("POST", "/v1/connectors/"), ("POST", "/v1/uploads"), ("POST", "/v1/documents"), ("POST", "/v1/sources"),
    ("PUT", "/v1/sources/"), ("POST", "/v1/webhooks"), ("POST", "/v1/benchmarks/runs"), ("POST", "/v1/admin/"),
    ("PUT", "/v1/admin/"),
)


def demo_mode() -> bool:
    return os.environ.get("PROVENANCE_DEMO_MODE", "0") == "1"


@app.middleware("http")
async def _demo_guard(request, call_next):
    if demo_mode():
        path, method = request.url.path, request.method
        if any(method == m and path.startswith(p) for m, p in DEMO_BLOCKED):
            return JSONResponse({"detail": "disabled in the public demo (PROVENANCE_DEMO_MODE=1)"}, status_code=403)
    return await call_next(request)


def eng() -> Engine:
    if STATE.engine is None:
        STATE.load_demo(evaluate_now=False)
    return STATE.engine  # type: ignore[return-value]


def current_user(request: Request, authorization: str | None = Header(default=None),
                 x_user: str | None = Header(default=None)) -> User:
    e = eng()

    def provision(u: User) -> None:
        with STATE.lock:
            e.add_user(u)
            e.store.audit("system", "user.provisioned", {"id": u.id, "email": u.email}, date.today().isoformat())
    try:
        return auth.resolve(e, authorization=authorization, x_user=x_user,
                            client_ip=request.client.host if request.client else None,
                            headers={k.lower(): v for k, v in request.headers.items()}, provision=provision)
    except auth.AuthError as ex:
        raise HTTPException(ex.status, ex.detail)


@app.get("/v1/auth")
def auth_mode() -> dict:
    """Unauthenticated: tells the UI whether to show the development user switcher."""
    return {"mode": auth.mode()}


def rate(name: str):
    """Dependency: a per-user token bucket (see limits.py); 429 with Retry-After when it is empty."""
    def dep(user: User = Depends(current_user)) -> None:
        try:
            LIMITER.hit(name, user.id)
        except RateLimited as ex:
            raise HTTPException(429, str(ex), headers={"Retry-After": str(max(1, round(ex.retry_after)))})
    return dep


def require(user: User, *roles: str) -> None:
    if not set(roles) & set(user.roles):
        raise HTTPException(403, f"requires role: {' or '.join(roles)}")


def _visible(e: Engine, user: User, cf) -> bool:
    if {"admin", "auditor"} & set(user.roles):
        return True
    return user.id in cf.owners


# ----------------------------------------------------------------------- directory
@app.get("/v1/me")
@reads
def me(user: User = Depends(current_user)) -> dict:
    e = eng()
    owned = [s.id for s in e.sources.values() if user.id in s.owner_ids]
    return {**asdict(user), "owned_sources": len(owned)}


def proxy_user(request: Request, authorization: str | None = Header(default=None),
               x_user: str | None = Header(default=None)) -> User | None:
    """The signed-in user in proxy mode; None in dev mode, where the directory is public by design."""
    return current_user(request, authorization, x_user) if auth.mode() == "proxy" else None


@app.get("/v1/users")
@reads
def users(viewer: User | None = Depends(proxy_user)) -> list[dict]:
    """Directory for the dev user switcher. With a sign-in proxy: admins see everyone, others only themselves."""
    e = eng()
    pool = list(e.users.values())
    if viewer is not None and "admin" not in viewer.roles:
        pool = [viewer]
    out = []
    for u in pool:
        open_n = sum(1 for c in e.open_conflicts() if u.id in c.owners)
        out.append({"id": u.id, "name": u.name, "team": u.team, "roles": u.roles, "open_conflicts": open_n})
    return sorted(out, key=lambda x: (-x["open_conflicts"], x["name"]))


# ----------------------------------------------------------------------- conflicts
@app.get("/v1/conflicts")
@reads
def list_conflicts(user: User = Depends(current_user), owner: str | None = None, severity_min: float = 0,
                   type: str | None = None, state: str | None = "open", entity_id: str | None = None,
                   limit: int = Query(200, le=2000)) -> dict:
    require(user, "owner", "admin", "auditor")
    e = eng()
    rows = []
    for cf in e.conflicts.values():
        if not _visible(e, user, cf):
            continue
        if owner and owner not in cf.owners:
            continue
        if type and cf.type != type:
            continue
        if entity_id and cf.entity_id != entity_id:
            continue
        if state == "open" and cf.state not in OPEN_STATES:
            continue
        if state and state not in ("open", "all") and cf.state != state:
            continue
        if cf.severity < severity_min:
            continue
        v = e.conflict_view(cf.id, user)
        v.pop("decisions", None)
        rows.append(v)
    rows.sort(key=lambda r: -r["severity"])
    return {"total": len(rows), "items": rows[:limit]}


@app.get("/v1/conflicts/{cid}")
@reads
def get_conflict(cid: str, user: User = Depends(current_user)) -> dict:
    e = eng()
    cf = e.conflicts.get(cid)
    if not cf:
        raise HTTPException(404, "no such conflict")
    if not _visible(e, user, cf):
        raise HTTPException(403, "only owners of either side, admins and auditors can view this conflict")
    return e.conflict_view(cid, user)


class DecisionIn(BaseModel):
    action: Action
    reason: str = ""
    target_claim: str = ""
    scope_note: dict[str, Any] | None = None
    defer_days: int = Field(14, ge=1, le=180)
    suggestion_id: str = ""


@app.post("/v1/conflicts/{cid}/decisions")
@writes
def decide(cid: str, body: DecisionIn, user: User = Depends(current_user)) -> dict:
    e = eng()
    if cid not in e.conflicts:
        raise HTTPException(404, "no such conflict")
    with STATE.lock:
        try:
            d = e.decide(cid, user.id, body.action.value, body.reason, body.target_claim, body.scope_note, body.defer_days,
                         suggestion_id=body.suggestion_id)
        except Forbidden as ex:
            raise HTTPException(403, str(ex))
        except ValueError as ex:
            raise HTTPException(422, str(ex))
        if body.action == Action.RETIRE and STATE.answerer:
            STATE.answerer.retriever.build()
    return {"decision": asdict(d), "conflict": e.conflict_view(cid, user)}


# ----------------------------------------------------------------------- inbox, entities
@app.get("/v1/owners/me/inbox")
@reads
def inbox(user: User = Depends(current_user)) -> dict:
    require(user, "owner")
    e = eng()
    conflicts = [e.conflict_view(c.id, user) for c in e.open_conflicts() if user.id in c.owners]
    for c in conflicts:
        c.pop("decisions", None)
    conflicts.sort(key=lambda r: -r["severity"])
    deferred = [e.conflict_view(c.id, user) for c in e.conflicts.values() if c.state == "deferred" and user.id in c.owners]
    decay = [{**asdict(d), "title": e.sources[d.source_id].title} for d in e.decay() if user.id in e.sources[d.source_id].owner_ids]
    return {"conflicts": conflicts, "deferred": deferred, "decay": decay}


@app.get("/v1/entities")
@reads
def search_entities(q: str = "", user: User = Depends(current_user), limit: int = 30) -> list[dict]:
    e = eng()
    counts: dict[str, int] = {}
    for c in e.claims.values():
        if c.active and not c.boilerplate:
            counts[c.entity_id] = counts.get(c.entity_id, 0) + 1
    open_by: dict[str, int] = {}
    for cf in e.open_conflicts():
        open_by[cf.entity_id] = open_by.get(cf.entity_id, 0) + 1
    if q:
        ids = [eid for eid, _ in e.resolver.candidates(q, 0.25)]
        ids += [x.id for x in e.entities.values() if q.lower() in x.canonical_name.lower() and x.id not in ids]
    else:
        ids = sorted(counts, key=lambda i: (-open_by.get(i, 0), -counts[i]))
    out = []
    for eid in ids:
        ent = e.entities.get(eid)
        if not ent or eid not in counts:
            continue
        out.append({"id": eid, "name": ent.canonical_name, "type": ent.type, "aliases": ent.aliases,
                    "review_state": ent.review_state, "claims": counts[eid], "open_conflicts": open_by.get(eid, 0)})
    return out[:limit]


@app.get("/v1/entities/{eid}/timeline")
@reads
def timeline(eid: str, user: User = Depends(current_user)) -> dict:
    e = eng()
    ent = e.entities.get(eid)
    if not ent:
        raise HTTPException(404, "no such entity")
    rows = e.timeline(eid, user)
    if not any(not r["redacted"] for r in rows):
        raise HTTPException(403, "you cannot read any claim about this entity")
    return {"entity": asdict(ent), "claims": rows}


class AliasIn(BaseModel):
    alias: str
    op: str = Field("add", pattern="^(add|remove)$")
    approve: bool = True


@app.post("/v1/entities/{eid}/aliases")
@writes
def alias(eid: str, body: AliasIn, user: User = Depends(current_user)) -> dict:
    require(user, "admin", "steward")
    e = eng()
    ent = e.entities.get(eid)
    if not ent:
        raise HTTPException(404, "no such entity")
    with STATE.lock:
        if body.op == "add":
            e.resolver.add_alias(eid, body.alias)
        elif body.alias in ent.aliases:
            ent.aliases.remove(body.alias)
            e.resolver._rebuild()
        if body.approve:
            ent.review_state = "approved"
            e.resolver._rebuild()
        e.store.put("entity", ent.id, asdict(ent))
        e.store.audit(user.id, f"alias.{body.op}", {"entity": eid, "alias": body.alias}, date.today().isoformat())
    return asdict(ent)


# ----------------------------------------------------------------------- ask
class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@app.post("/v1/ask")
@reads
def ask(body: AskIn, user: User = Depends(current_user), _r: None = Depends(rate("ask"))) -> dict:
    a = STATE.answerer.ask(body.question, user)  # type: ignore[union-attr]
    return asdict(a)


class AnswerFeedbackIn(BaseModel):
    helpful: bool
    comment: str = Field("", max_length=1000)


@app.post("/v1/answers/{aid}/feedback")
@writes
def answer_feedback(aid: str, body: AnswerFeedbackIn, user: User = Depends(current_user)) -> dict:
    e = eng()
    if aid not in e.answers:
        raise HTTPException(404, "no such answer")
    try:
        return asdict(e.answer_feedback(aid, user.id, body.helpful, body.comment))
    except Forbidden as ex:
        raise HTTPException(403, str(ex))


@app.post("/v1/ask/stream")
def ask_stream(body: AskIn, user: User = Depends(current_user), _r: None = Depends(rate("ask"))) -> StreamingResponse:
    """Server-sent events: stage progress, answer sentences (each filtered before sending), then a done event."""
    import json
    if STATE.agent is None:
        raise HTTPException(503, "agent not initialised")

    def gen():
        with STATE.lock.read():   # counted, not thread-owned: safe across the thread pool's iterations
            for ev in STATE.agent.stream(body.question, user.id):
                yield f"event: {ev['type']}\ndata: {json.dumps(ev, default=str)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/v1/agent/ask")
@reads
def agent_ask(body: AskIn, user: User = Depends(current_user), _r: None = Depends(rate("ask"))) -> dict:
    """Full EKIP agent graph: planner -> documents / SQL / web -> synthesize -> verify."""
    if STATE.agent is None:
        raise HTTPException(503, "agent not initialised")
    out = STATE.agent.run(body.question, user.id)
    res = {k: out.get(k) for k in ("question", "answer", "routes", "plan_reason", "verified", "degraded", "conflict",
                                   "conflict_ids", "citations", "notes", "trace", "latency_ms", "components", "sql", "cost")}
    res["answer_id"] = (out.get("documents") or {}).get("answer_id", "")
    return res


@app.get("/v1/platform")
@reads
def platform_info(user: User = Depends(current_user)) -> dict:
    from .platform.config import settings
    from .platform.llm import _BREAKERS
    s = settings()
    e = eng()
    return {"store": type(e.store).__name__, "db": "postgresql" if s.db.startswith("postgres") else "sqlite",
            "retrieval": STATE.answerer.retriever.description if STATE.answerer else None,
            "llm": s.llm, "generation_model": s.generation_model if s.llm_enabled else None,
            "judge": e.judge.version, "web_research": bool(STATE.agent and STATE.agent.web.enabled),
            "web_allowlist": s.web_allowlist, "sql_agent": bool(STATE.agent and STATE.agent.sql),
            "otlp": bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")),
            "demo_mode": demo_mode(),
            "circuit_breakers": {k: v.state for k, v in _BREAKERS.items()}}


@app.get("/metrics")
def metrics() -> PlainTextResponse:
    from .platform.telemetry import metrics_text
    if STATE.engine is not None:   # refresh operational gauges at scrape time
        from .ops import signals
        try:
            with STATE.lock.read():
                signals(STATE.engine, STATE.quality)
        except Exception:
            pass
    return PlainTextResponse(metrics_text().decode(), media_type="text/plain; version=0.0.4")


# ----------------------------------------------------------------------- ingestion
class SourceIn(BaseModel):
    title: str
    type: str = "policy"
    owner_team: str = ""
    owner_ids: list[str] = []
    access_groups: list[str] = ["all-staff"]
    sensitivity: str = "general"
    review_interval_days: int = 365


@app.post("/v1/sources")
@writes
def create_source(body: SourceIn, user: User = Depends(current_user)) -> dict:
    require(user, "owner", "admin")
    e = eng()
    try:   # an empty owner list is refused here too (CF-07: unowned sources are never indexed)
        check_grant(user, e.users, body.owner_ids, body.access_groups, body.sensitivity)
    except GrantError as ex:
        raise HTTPException(ex.status, str(ex))
    src = Source(f"src-{uuid.uuid4().hex[:10]}", body.title, body.type, body.owner_team, body.owner_ids,
                 body.access_groups, body.sensitivity, body.review_interval_days, date.today().isoformat())
    try:
        e.add_source(src)
    except OwnerRequired as ex:
        raise HTTPException(422, str(ex))
    return asdict(src)


class DocumentIn(BaseModel):
    source_id: str
    content: str = Field(min_length=1, max_length=2_000_000)
    effective_date: str = Field(default_factory=lambda: date.today().isoformat(), pattern=r"^\d{4}-\d{2}-\d{2}$")


@app.post("/v1/documents")
@writes
def ingest(body: DocumentIn, user: User = Depends(current_user), _r: None = Depends(rate("document"))) -> dict:
    e = eng()
    src = e.sources.get(body.source_id)
    if not src:
        raise HTTPException(404, "unknown source; register it with an owner first")
    if user.id not in src.owner_ids and "admin" not in user.roles:
        raise HTTPException(403, "only the source owner or an admin can ingest")
    with STATE.lock:
        r = e.ingest(body.source_id, body.content, body.effective_date)
        STATE.answerer.retriever.build()  # type: ignore[union-attr]
    return asdict(r)


@app.post("/v1/uploads")
def upload(file: UploadFile = File(...), owner_team: str = Form(""), owner_ids: str = Form(""),
           access_groups: str = Form("all-staff"), type: str = Form("policy"), sensitivity: str = Form("general"),
           effective_date: str = Form(""), source_id: str = Form(""), wait: bool = Form(True),
           user: User = Depends(current_user), _r: None = Depends(rate("upload"))) -> dict:
    """Upload a file (md, txt, html, MediaWiki xml, docx, pdf, json). An owner is required (CF-07).

    A plain `def`, so FastAPI runs it in the thread pool: parsing and ingesting never block the event loop.
    The body is read only up to the size cap, and parsing runs in a separate, time- and memory-limited
    process (ingest/sandbox.py)."""
    from .ingest.connectors import event_from_parsed
    from .ingest.parsers import UnsupportedFormat
    from .ingest.sandbox import ParseTimeout, parse_isolated
    require(user, "owner", "admin")
    cap = int(os.environ.get("PROVENANCE_UPLOAD_MAX_BYTES", "20000000"))
    raw = file.file.read(cap + 1)
    if len(raw) > cap:
        raise HTTPException(413, f"file is larger than {cap:,} bytes")
    try:
        doc = parse_isolated(raw, file.filename or "upload.txt")
    except ParseTimeout as ex:
        raise HTTPException(422, str(ex))
    except UnsupportedFormat as ex:
        raise HTTPException(415, str(ex))
    meta = {"owner_team": owner_team or user.team, "owner_ids": [x for x in owner_ids.split(",") if x] or [user.id],
            "access_groups": [x for x in access_groups.split(",") if x], "type": type, "sensitivity": sensitivity}
    if effective_date:
        meta["effective_date"] = effective_date
    if source_id:
        meta["source_id"] = source_id
    ev = event_from_parsed(doc, meta, raw, file.filename or "", "upload", f"upload|{user.id}|{file.filename}")
    existing = eng().sources.get(ev.source_id)
    if existing and user.id not in existing.owner_ids and "admin" not in user.roles:
        raise HTTPException(403, "only the source owner or an admin can add a version")
    if not existing:   # a new source: check the final owners and audience, front matter included
        try:
            check_grant(user, eng().users, list(ev.meta.get("owner_ids") or []), list(ev.meta.get("access_groups") or []),
                        str(ev.meta.get("sensitivity", "general")))
        except GrantError as ex:
            raise HTTPException(ex.status, str(ex))
    if wait:
        t = STATE.worker.run_now([ev])[0]  # type: ignore[union-attr]
    else:
        tid = STATE.worker.submit(ev)  # type: ignore[union-attr]
        t = STATE.worker.tickets[tid]  # type: ignore[union-attr]
    if t.get("state") == "failed":
        raise HTTPException(422, t["error"])
    return {"format": doc.format, "title": ev.title, **t}


@app.get("/v1/ingestion")
@reads
def ingestion_status(user: User = Depends(current_user)) -> dict:
    require(user, "admin", "owner")
    w = STATE.worker
    return {"freshness": w.report() if w else None, "tickets": list(w.tickets.values())[-50:] if w else []}


class FolderIn(BaseModel):
    path: str


@app.post("/v1/connectors/folder")
def sync_folder(body: FolderIn, user: User = Depends(current_user)) -> dict:
    """Admin: scan a server-side folder; files without a declared owner are skipped, never indexed."""
    from .ingest.connectors import FolderConnector
    require(user, "admin")
    root = Path(body.path)
    if not root.is_dir():
        raise HTTPException(404, "no such folder")
    events, skipped = FolderConnector(root).scan()
    done = STATE.worker.run_now(events)  # type: ignore[union-attr]
    return {"ingested": sum(1 for t in done if t.get("state") == "done"), "failed": [t for t in done if t.get("state") == "failed"],
            "skipped": skipped}


class RepoIn(BaseModel):
    path: str
    name: str
    owner_team: str = "Platform Architecture"


@app.post("/v1/connectors/repository")
@writes
def sync_repo(body: RepoIn, user: User = Depends(current_user)) -> dict:
    """Admin: read CODEOWNERS, deployment manifests and config files as claims (code-versus-documentation)."""
    from .codecheck import CodeConnector
    require(user, "admin")
    if not Path(body.path).is_dir():
        raise HTTPException(404, "no such folder")
    with STATE.lock:
        r = CodeConnector(eng(), STATE.snapshots).sync(body.path, body.name, body.owner_team, [user.id])
        STATE.answerer.retriever.build()  # type: ignore[union-attr]
    return r


class ThresholdIn(BaseModel):
    threshold: float = Field(ge=0.0, le=100.0)   # severity scores run 0-100


@app.put("/v1/sources/{sid}/threshold")
@writes
def set_threshold(sid: str, body: ThresholdIn, user: User = Depends(current_user)) -> dict:
    """Per-source severity threshold: conflicts below it are suppressed (reversible, audited)."""
    e = eng()
    src = e.sources.get(sid)
    if not src:
        raise HTTPException(404, "no such source")
    if user.id not in src.owner_ids and "admin" not in user.roles:
        raise HTTPException(403, "only the source owner or an admin can set the threshold")
    with STATE.lock:
        return e.set_source_threshold(sid, body.threshold, user.id)


@app.get("/v1/impact")
@reads
def impact(source_id: str = "", entity_id: str = "", days: int = Query(30, ge=1, le=365),
           user: User = Depends(current_user)) -> dict:
    """Change impact: documents and recent answers that depend on a policy or entity (restricted ones redacted)."""
    e = eng()
    if source_id and source_id in e.sources and not can_read(user, e.sources[source_id]):
        raise HTTPException(404, "no such source")
    try:
        return e.impact(user, source_id, entity_id, days)
    except ValueError as ex:
        raise HTTPException(422, str(ex))


@app.get("/v1/sources/{sid}")
@reads
def source_detail(sid: str, user: User = Depends(current_user)) -> dict:
    e = eng()
    s = e.sources.get(sid)
    if not s:
        raise HTTPException(404, "no such source")
    if not can_read(user, s):
        return {"id": s.id, "type": s.type, "owner_team": s.owner_team, "redacted": True}
    versions = sorted((v for v in e.versions.values() if v.source_id == sid), key=lambda v: v.version)
    claims = [c for c in e.claims.values() if c.source_id == sid and c.active and not c.boilerplate]
    return {**asdict(s), "redacted": False,
            "versions": [{"id": v.id, "version": v.version, "status": v.status, "effective_date": v.effective_date,
                          "content": v.content, "sections": [asdict(x) for x in v.sections]} for v in versions],
            "claims": [{"id": c.id, "subject": c.subject, "value": c.value.get("raw"), "scope": c.scope,
                        "span": c.span.text, "entity_id": c.entity_id} for c in claims],
            "open_conflicts": len(e.conflicts_for_claims({c.id for c in claims}))}


@app.get("/v1/sources")
@reads
def source_health(user: User = Depends(current_user)) -> list[dict]:
    """Source health: claims, open conflicts, decay, extraction failures."""
    e = eng()
    decay = {d.source_id: d for d in e.decay()}
    open_by: dict[str, int] = {}
    for cf in e.open_conflicts():
        for x in (cf.claim_a, cf.claim_b):
            sid = e.claims[x].source_id
            open_by[sid] = open_by.get(sid, 0) + 1
    rejected = {}
    for row in e.ingest_log:
        rejected[row["source_id"]] = rejected.get(row["source_id"], 0) + row["rejected"]
    out = []
    for s in e.sources.values():
        mine = user.id in s.owner_ids
        if not (mine or {"admin", "auditor"} & set(user.roles)):
            continue
        out.append({"id": s.id, "title": s.title if can_read(user, s) else f"[restricted {s.type}]", "type": s.type,
                    "owner_team": s.owner_team, "sensitivity": s.sensitivity, "open_conflicts": open_by.get(s.id, 0),
                    "stale": s.id in decay, "decay_reasons": decay[s.id].reasons if s.id in decay else [],
                    "rejected_claims": rejected.get(s.id, 0), "review_interval_days": s.review_interval_days,
                    "severity_threshold": s.severity_threshold, "language": s.language, "mine": mine})
    out.sort(key=lambda r: (-r["open_conflicts"], -int(r["stale"])))
    return out


@app.get("/v1/decay")
@reads
def decay(user: User = Depends(current_user)) -> list[dict]:
    e = eng()
    out = []
    for d in e.decay():
        s = e.sources[d.source_id]
        if user.id in s.owner_ids or {"admin", "auditor"} & set(user.roles):
            out.append({**asdict(d), "title": s.title if can_read(user, s) else f"[restricted {s.type}]",
                        "owner_team": s.owner_team})
    return out


# ----------------------------------------------------------------------- admin
class RuleIn(BaseModel):
    pattern: str = Field(min_length=1, max_length=300)
    source_id: str = ""
    reason: str = ""
    days: int = Field(90, ge=1, le=365)
    approved_by: str = ""


@app.get("/v1/suppression-rules")
@reads
def list_rules(user: User = Depends(current_user)) -> list[dict]:
    require(user, "admin")
    e = eng()
    return [{**asdict(r), "suppressing": sum(1 for c in e.conflicts.values() if c.suppressed_by == r.id and c.state == "suppressed")}
            for r in e.rules.values()]


@app.post("/v1/suppression-rules")
@writes
def create_rule(body: RuleIn, user: User = Depends(current_user)) -> dict:
    require(user, "admin")
    e = eng()
    rule = SuppressionRule(f"rule-{uuid.uuid4().hex[:8]}", body.pattern, user.id,
                           (date.today() + timedelta(days=body.days)).isoformat(), body.source_id, body.reason,
                           approved_by=body.approved_by)
    with STATE.lock:
        try:
            n = e.add_rule(rule)
        except Forbidden as ex:
            raise HTTPException(403, str(ex))
        except Exception as ex:
            raise HTTPException(422, f"invalid rule: {ex}")
    return {"rule": asdict(rule), "suppressed": n}


@app.delete("/v1/suppression-rules/{rid}")
@writes
def delete_rule(rid: str, user: User = Depends(current_user)) -> dict:
    require(user, "admin")
    e = eng()
    if rid not in e.rules:
        raise HTTPException(404, "no such rule")
    with STATE.lock:
        n = e.remove_rule(rid, user.id)
    return {"reopened": n}


@app.get("/v1/feedback")
@reads
def feedback(user: User = Depends(current_user)) -> list[dict]:
    require(user, "admin", "ml", "owner")
    return eng().feedback


@app.post("/v1/feedback/{fid}")
@writes
def review_feedback(fid: str, accept: bool, user: User = Depends(current_user)) -> dict:
    """Review a proposed label; one in five items needs a second, independent label."""
    from . import failures
    require(user, "owner", "admin", "ml")
    try:
        with STATE.lock:
            return failures.review_feedback(eng(), fid, user.id, accept)
    except KeyError:
        raise HTTPException(404, "no such feedback")
    except ValueError as ex:
        raise HTTPException(409, str(ex))


@app.get("/v1/feedback/agreement")
@reads
def feedback_agreement(user: User = Depends(current_user)) -> dict:
    from . import failures
    require(user, "admin", "ml")
    return failures.labelling_agreement(eng())


@app.post("/v1/digests/run")
@writes
def run_digests(user: User = Depends(current_user)) -> list[dict]:
    require(user, "admin")
    return eng().run_digests()


@app.get("/v1/notifications/me")
@reads
def my_notifications(user: User = Depends(current_user)) -> list[dict]:
    return [asdict(n) for n in eng().notifications if n.recipient_id == user.id][:200]


@app.get("/v1/events")
@reads
def events(after: int = 0, user: User = Depends(current_user)) -> list[dict]:
    require(user, "admin")
    return eng().store.events(after)


@app.get("/v1/audit/verify")
@reads
def audit_verify(user: User = Depends(current_user)) -> dict:
    """Recompute the hash chains of the decision log and the audit log. `head` values are worth
    recording outside the database: a matching chain then also rules out a full rewrite."""
    require(user, "admin", "auditor")
    st = eng().store
    return {t: st.verify_chain(t) for t in ("decisions", "audit_log")}


class WebhookIn(BaseModel):
    url: str
    secret: str = Field(min_length=16)


@app.post("/v1/webhooks")
@writes
def add_webhook(body: WebhookIn, user: User = Depends(current_user)) -> dict:
    require(user, "admin")
    sub = Subscription(f"wh-{uuid.uuid4().hex[:8]}", body.url, body.secret)
    STATE.dispatcher.subscribe(sub)  # type: ignore[union-attr]
    return {"id": sub.id, "url": sub.url, "events": sub.events}


# ----------------------------------------------------------------------- quality and export
@app.get("/v1/metrics/quality")
@reads
def quality(user: User = Depends(current_user)) -> dict:
    require(user, "admin", "ml", "auditor", "owner")
    e = eng()
    from collections import Counter
    states = Counter(c.state for c in e.conflicts.values())
    types = Counter(c.type for c in e.open_conflicts())
    decided = [c for c in e.conflicts.values() if c.state == "decided" and c.resolved_at]
    live = {"conflicts_by_state": dict(states), "open_by_type": dict(types), "decisions": len(e.decision_log),
            "suppressed_share": round(states.get("suppressed", 0) / max(1, len(e.conflicts)), 3),
            "documents": e.stats["documents"], "claims": e.stats["claims"],
            "judge_calls": e.stats["judge_calls"], "entities_pending_review": sum(1 for x in e.entities.values() if x.review_state != "approved"),
            "feedback_examples": len(e.feedback), "resolved": len(decided)}
    return {"live": live, "benchmark": STATE.quality}


# ----------------------------------------------------------------------- suggestions (Phase 4)
@app.get("/v1/conflicts/{cid}/suggestion")
@writes
def suggestion(cid: str, user: User = Depends(current_user)) -> dict:
    """A drafted resolution, labelled as a suggestion. An owner still decides."""
    e = eng()
    if cid not in e.conflicts or not _visible(e, user, e.conflicts[cid]):
        raise HTTPException(404, "no such conflict")
    with STATE.lock:
        return STATE.suggester.suggest(cid, user)  # type: ignore[union-attr]


# ----------------------------------------------------------------------- severity
class WeightsIn(BaseModel):
    weights: dict[str, float]


@app.put("/v1/admin/severity-weights")
@writes
def put_weights(body: WeightsIn, user: User = Depends(current_user)) -> dict:
    require(user, "admin")
    try:
        with STATE.lock:
            return eng().set_severity_weights(body.weights, user.id)
    except ValueError as ex:
        raise HTTPException(422, str(ex))


@app.post("/v1/admin/severity-weights/tune")
@writes
def tune_weights(apply: bool = False, user: User = Depends(current_user)) -> dict:
    """Grid-search weights against owners' impact ratings; returns the proposal, applies it only when asked."""
    require(user, "admin", "ml")
    e = eng()
    try:
        r = e.tune_severity_weights()
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    if apply:
        with STATE.lock:
            r["applied"] = e.set_severity_weights(r["best"], user.id)
    return r


class ImpactIn(BaseModel):
    impact: int = Field(ge=0, le=3)


@app.post("/v1/conflicts/{cid}/impact")
@writes
def rate_impact(cid: str, body: ImpactIn, user: User = Depends(current_user)) -> dict:
    e = eng()
    if cid not in e.conflicts:
        raise HTTPException(404, "no such conflict")
    try:
        e.rate_impact(cid, user.id, body.impact)
    except Forbidden as ex:
        raise HTTPException(403, str(ex))
    return {"conflict_id": cid, "impact": body.impact}


# ----------------------------------------------------------------------- preferences, reports, ops
class PrefsIn(BaseModel):
    digest: str = Field(pattern="^(daily|weekly|off)$")


@app.put("/v1/me/preferences")
@writes
def preferences(body: PrefsIn, user: User = Depends(current_user)) -> dict:
    eng().set_digest(user.id, body.digest)
    return {"digest": body.digest}


@app.get("/v1/reports/weekly")
@reads
def weekly(user: User = Depends(current_user)) -> dict:
    """Pilot report: online metrics, failure-loop summary, labelling agreement."""
    from . import failures
    require(user, "admin", "ml", "auditor")
    e = eng()
    return {"online": e.online_metrics(7), "online_30d": e.online_metrics(30), "failures": failures.weekly_report(e),
            "labelling": failures.labelling_agreement(e)}


@app.get("/v1/ops")
@reads
def ops_signals(user: User = Depends(current_user)) -> dict:
    from .ops import signals
    require(user, "admin", "ml", "auditor")
    base = None
    bp = Path(os.environ.get("PROVENANCE_BASELINE", "reports/baseline.json"))
    if bp.exists():
        import json
        base = json.loads(bp.read_text(encoding="utf-8"))
    out = signals(eng(), STATE.quality, base)
    if STATE.worker:
        out["freshness"] = STATE.worker.report()
    return out


# ----------------------------------------------------------------------- failure loop
class FailureIn(BaseModel):
    description: str = Field(min_length=3, max_length=2000)
    trace: dict[str, Any] = {}
    root_cause: str = ""


@app.post("/v1/failures")
@writes
def report_failure(body: FailureIn, user: User = Depends(current_user)) -> dict:
    from . import failures
    try:
        with STATE.lock:
            return asdict(failures.report_failure(eng(), user.id, body.description, body.trace, body.root_cause))
    except ValueError as ex:
        raise HTTPException(422, str(ex))


@app.get("/v1/failures")
@reads
def list_failures(user: User = Depends(current_user)) -> list[dict]:
    require(user, "admin", "ml")
    return [asdict(f) for f in eng().failures.values()]


@app.post("/v1/failures/{fid}/case")
@reads
def failure_case(fid: str, user: User = Depends(current_user)) -> dict:
    from . import failures
    require(user, "admin", "ml")
    if fid not in eng().failures:
        raise HTTPException(404, "no such failure")
    return failures.to_benchmark_case(eng(), fid)


@app.post("/v1/failures/{fid}/status")
@writes
def failure_status(fid: str, status: str, user: User = Depends(current_user)) -> dict:
    from . import failures
    require(user, "admin", "ml")
    if fid not in eng().failures:
        raise HTTPException(404, "no such failure")
    try:
        return asdict(failures.set_status(eng(), fid, status, user.id))
    except ValueError as ex:
        raise HTTPException(422, str(ex))


@app.get("/v1/benchmarks/v2")
@reads
def benchmark_v2(user: User = Depends(current_user)) -> dict:
    from .benchmark.v2 import build
    require(user, "admin", "ml")
    return build(eng(), STATE.case)


class RunIn(BaseModel):
    seed: int = 7
    ablations: bool = False


@app.post("/v1/benchmarks/runs")
def run_benchmark(body: RunIn, user: User = Depends(current_user)) -> dict:
    require(user, "admin", "ml")
    res = evaluate(generate(body.seed), ablations=body.ablations)
    if body.seed == (STATE.case or {}).get("seed"):
        STATE.quality = res
    return res


@app.get("/v1/exports/decisions")
@reads
def export(user: User = Depends(current_user), format: str = Query("json", pattern="^(json|csv)$"),
           source_id: str = "", since: str = "", until: str = ""):
    try:
        rows = eng().export_decisions(user, source_id, since, until)
    except Forbidden as ex:
        raise HTTPException(403, str(ex))
    if format == "json":
        return JSONResponse(rows)
    buf = io.StringIO()
    cols = ["decision_id", "conflict_id", "conflict_type", "entity", "claim_a", "claim_b", "source_a", "source_b",
            "action", "owner", "timestamp", "reason", "versions_before", "versions_after"]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=provenance-decisions.csv"})


@app.post("/v1/admin/tick")
@writes
def tick(user: User = Depends(current_user)) -> dict:
    require(user, "admin")
    return {"reopened_deferred": eng().tick()}


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": STATE.engine is not None}


APP = WEB / "app"  # built React UI (frontend/, `npm run build`); committed so pip and Docker need no Node
if (APP / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=APP / "assets"), name="assets")


@app.get("/")
def index() -> FileResponse:
    page = APP / "index.html"
    return FileResponse(page if page.exists() else WEB / "index.html")


@app.get("/classic")
def classic() -> FileResponse:
    """The earlier single-file UI, kept as a fallback."""
    return FileResponse(WEB / "index.html")
