"""Production hardening: locking, sign-in proxy, upload limits, grants, audit chain, rate limits, FX, external eval."""
import io
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from provenance import api
from provenance.concurrency import RWLock
from provenance.ingest.worker import IngestionWorker
from provenance.models import SpanRef
from provenance.platform.agent import Agent
from provenance.platform.config import Settings
from provenance.qa import Answerer
from provenance.store import Store
from provenance.webhooks import Dispatcher

from .conftest import load_all, make_engine

H = lambda uid: {"Authorization": f"Bearer {uid}"}


@pytest.fixture
def client():
    eng = load_all(make_engine())
    api.STATE.engine = eng
    api.STATE.answerer = Answerer(eng)
    api.STATE.dispatcher = Dispatcher(eng.store)
    api.STATE.quality = None
    api.STATE.worker = IngestionWorker(eng, api.STATE.lock, on_batch=api.STATE.answerer.retriever.build)
    api.STATE.agent = Agent(eng, api.STATE.answerer, Settings(llm="none", tavily_key=""), llm=None, warehouse="")
    return TestClient(api.app), eng


# ---------------------------------------------------------------- readers-writer lock
def test_rwlock_readers_share_writers_exclude():
    lock, inside, peak, order = RWLock(), [0], [0], []

    def reader():
        with lock.read():
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
            time.sleep(0.05)
            inside[0] -= 1

    ts = [threading.Thread(target=reader) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert peak[0] > 1                                  # readers ran together

    with lock:                                          # re-entrant writer, and a read inside a write
        with lock:
            with lock.read():
                order.append("nested")
    got = []

    def writer():
        with lock.write():
            got.append("w")

    with lock.read():
        t = threading.Thread(target=writer)
        t.start()
        time.sleep(0.05)
        assert got == []                                # the writer waits for the reader
    t.join(1)
    assert got == ["w"] and order == ["nested"]


@pytest.mark.parametrize("method,path,body", [
    ("get", "/v1/entities", None), ("get", "/v1/conflicts?state=all", None), ("get", "/v1/sources", None),
    ("post", "/v1/ask", {"question": "What is the laptop refresh cycle?"}),
    ("post", "/v1/ask/stream", {"question": "What is the laptop refresh cycle?"}),
])
def test_read_endpoints_wait_for_a_writer(client, method, path, body):
    """Deterministic: while a write holds the lock, readers must not run (before the lock existed they did)."""
    c, _ = client
    done = threading.Event()

    def call():
        r = getattr(c, method)(path, headers=H("admin"), **({"json": body} if body else {}))
        assert r.status_code == 200
        done.set()

    with api.STATE.lock:
        t = threading.Thread(target=call)
        t.start()
        assert not done.wait(0.3), f"{path} ran while a writer held the lock"
    t.join(10)
    assert done.is_set()


def test_reads_and_ingest_run_concurrently_without_errors(client):
    c, eng = client
    errors, stop = [], threading.Event()

    def ask():
        while not stop.is_set():
            for path in ("/v1/entities", "/v1/conflicts?state=all"):
                r = c.get(path, headers=H("admin"))
                if r.status_code != 200:
                    errors.append((path, r.status_code, r.text[:200]))
            r = c.post("/v1/ask", headers=H("emp"), json={"question": "What is the laptop refresh cycle?"})
            if r.status_code not in (200, 429):
                errors.append(("ask", r.status_code, r.text[:200]))

    readers = [threading.Thread(target=ask) for _ in range(4)]
    for t in readers:
        t.start()
    try:
        for i in range(12):
            body = {"source_id": "faq", "effective_date": "2026-06-01",
                    "content": f"# Travel FAQ\n\n## Meals\n\nThe laptop refresh cycle is {i + 5} years.\nThe hotel nightly rate cap is ${300 + i} per night.\n"}
            r = c.post("/v1/documents", headers=H("alice"), json=body)
            assert r.status_code == 200, r.text
    finally:
        stop.set()
        for t in readers:
            t.join(10)
    assert errors == []


# ---------------------------------------------------------------- sign-in proxy
SECRET = "s" * 32


@pytest.fixture
def proxy(monkeypatch, client):
    c, eng = client
    monkeypatch.setenv("PROVENANCE_AUTH", "proxy")
    monkeypatch.setenv("PROVENANCE_PROXY_SECRET", SECRET)
    eng.users["alice"].email = "alice@example.com"
    eng.users["admin"].email = "ada@example.com"
    return c, eng


def P(email, secret=SECRET):
    h = {"X-Forwarded-Email": email}
    if secret:
        h["X-Proxy-Secret"] = secret
    return h


def test_proxy_auth_trusts_only_the_proxy(proxy, monkeypatch):
    c, eng = proxy
    assert c.get("/v1/auth").json() == {"mode": "proxy"}
    assert c.get("/v1/me", headers=P("alice@example.com")).json()["id"] == "alice"
    assert c.get("/v1/me", headers=P("Alice@Example.com")).json()["id"] == "alice"       # case-insensitive
    assert c.get("/v1/me", headers=P("alice@example.com", secret="")).status_code == 401  # not from the proxy
    assert c.get("/v1/me", headers=P("alice@example.com", secret="x" * 32)).status_code == 401
    assert c.get("/v1/me", headers=H("admin")).status_code == 401                         # dev bearer is ignored
    assert c.get("/v1/me", headers={"X-Proxy-Secret": SECRET}).status_code == 401          # no identity
    assert c.get("/v1/me", headers=P("mallory@example.com")).status_code == 403           # not in the directory
    # the directory is no longer public: owners see themselves, admins see everyone
    assert c.get("/v1/users").status_code == 401
    assert [u["id"] for u in c.get("/v1/users", headers=P("alice@example.com")).json()] == ["alice"]
    assert len(c.get("/v1/users", headers=P("ada@example.com")).json()) == len(eng.users)
    # auto-provisioning creates an employee, audited
    monkeypatch.setenv("PROVENANCE_AUTO_PROVISION", "1")
    me = c.get("/v1/me", headers=P("new.person@example.com")).json()
    assert me["roles"] == ["employee"] and me["groups"] == ["all-staff"] and me["email"] == "new.person@example.com"
    assert any(e["action"] == "user.provisioned" for e in eng.store.audit_entries())


def test_proxy_mode_fails_closed_when_misconfigured(proxy, monkeypatch):
    c, _ = proxy
    monkeypatch.delenv("PROVENANCE_PROXY_SECRET")
    assert c.get("/v1/me", headers=P("alice@example.com", secret="")).status_code == 500
    monkeypatch.setenv("PROVENANCE_PROXY_TRUSTED", "10.0.0.0/8")
    assert c.get("/v1/me", headers=P("alice@example.com", secret="")).status_code == 401  # not from 10.x
    from_proxy = TestClient(api.app, client=("10.1.2.3", 50000))
    assert from_proxy.get("/v1/me", headers=P("alice@example.com", secret="")).json()["id"] == "alice"
    monkeypatch.setenv("PROVENANCE_PROXY_SECRET", SECRET)                                   # both set: both must hold
    assert from_proxy.get("/v1/me", headers=P("alice@example.com", secret="")).status_code == 401
    assert from_proxy.get("/v1/me", headers=P("alice@example.com")).status_code == 200
    monkeypatch.setenv("PROVENANCE_DEV_AUTH", "0")
    monkeypatch.delenv("PROVENANCE_AUTH")
    from provenance import auth
    assert auth.mode() == "proxy"                     # the older switch still selects proxy mode


def test_user_directory_file(tmp_path):
    from provenance.auth import load_directory
    f = tmp_path / "users.yaml"
    f.write_text("- {email: Ann@Corp.com, name: Ann, roles: [owner, admin], groups: [all-staff, finance], team: Finance}\n"
                 "- {id: bo, email: bo@corp.com}\n", encoding="utf-8")
    a, b = load_directory(f)
    assert (a.id, a.email, a.roles, a.team) == ("ann-corp-com", "ann@corp.com", ["owner", "admin"], "Finance")
    assert (b.id, b.roles, b.groups) == ("bo", ["employee"], ["all-staff"])


# ---------------------------------------------------------------- uploads
def _docx(xml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_upload_limits(client, monkeypatch):
    c, _ = client
    up = lambda name, data: c.post("/v1/uploads", headers=H("bob"), files={"file": (name, data, "application/octet-stream")},
                                   data={"owner_team": "IT"})
    lol = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]><mediawiki>&lol2;</mediawiki>'
    r = up("wiki.xml", lol)
    assert r.status_code == 415 and "DOCTYPE" in r.json()["detail"]
    bomb = _docx(b"<w:document xmlns:w='x'>" + b" " * 5_000_000 + b"</w:document>")
    assert len(bomb) < 1_000_000
    r = up("bomb.docx", bomb)
    assert r.status_code == 415 and ("100 MB" in r.json()["detail"] or "zip bomb" in r.json()["detail"])
    monkeypatch.setenv("PROVENANCE_UPLOAD_MAX_BYTES", "100")
    assert up("big.md", b"# Big\n\n" + b"x" * 200).status_code == 413
    monkeypatch.setenv("PROVENANCE_UPLOAD_MAX_BYTES", "20000000")
    monkeypatch.setenv("PROVENANCE_PARSE_TIMEOUT", "0.001")
    r = up("slow.md", b"# Memo\n\nThe laptop refresh cycle is 6 years.\n")
    assert r.status_code == 422 and "longer than" in r.json()["detail"]


def test_new_sources_cannot_grant_beyond_the_creator(client):
    c, eng = client
    memo = b"# Memo\n\n## Hardware\n\nThe laptop refresh cycle is 7 years.\n"
    up = lambda uid, **data: c.post("/v1/uploads", headers=H(uid), files={"file": ("memo.md", memo, "text/markdown")},
                                    data={"owner_team": "IT", **data})
    r = up("bob", owner_ids="alice")                         # alice is on another team
    assert r.status_code == 403 and "owners" in r.json()["detail"]
    r = up("bob", access_groups="comp")                      # bob is not in comp
    assert r.status_code == 403 and "groups" in r.json()["detail"]
    assert up("bob", owner_ids="ghost").status_code == 422
    # front matter inside the file is checked too
    sneaky = b"---\nowner_ids: [dana]\naccess_groups: [comp]\n---\n# Memo\n\nThe laptop refresh cycle is 7 years.\n"
    r = c.post("/v1/uploads", headers=H("bob"), files={"file": ("s.md", sneaky, "text/markdown")}, data={"owner_team": "IT"})
    assert r.status_code == 403
    assert up("admin", owner_ids="alice", access_groups="comp").status_code == 200   # admins may
    r = c.post("/v1/sources", headers=H("bob"), json={"title": "X", "owner_team": "IT", "owner_ids": ["bob"], "access_groups": ["it"]})
    assert r.status_code == 200
    r = c.post("/v1/sources", headers=H("bob"), json={"title": "X", "owner_team": "IT", "owner_ids": ["bob"], "access_groups": ["comp"]})
    assert r.status_code == 403


# ---------------------------------------------------------------- audit chain
def test_audit_and_decision_logs_are_hash_chained(tmp_path):
    db = str(tmp_path / "a.db")
    st = Store(db)
    for i in range(3):
        st.audit("u", "rule.create", {"i": i}, f"2026-01-0{i + 1}")
    st.append_decision({"id": "d1", "conflict_id": "c1", "action": "defer", "created_at": "2026-01-05"})
    assert st.verify_chain("audit_log")["ok"] and st.verify_chain("audit_log")["checked"] == 3
    assert st.verify_chain("decisions")["ok"]
    with pytest.raises(sqlite3.DatabaseError):           # append-only, enforced by the database
        st.db.execute("UPDATE audit_log SET actor='x' WHERE seq=2")
    with pytest.raises(sqlite3.DatabaseError):
        st.db.execute("DELETE FROM audit_log WHERE seq=2")
    # someone with full control drops the trigger and edits a row: the chain shows where
    st.db.execute("DROP TRIGGER audit_no_update")
    st.db.execute("UPDATE audit_log SET body='{\"i\": 99}' WHERE seq=2")
    st.db.commit()
    v = Store(db).verify_chain("audit_log")
    assert not v["ok"] and v["first_bad_seq"] == 2
    # a reopened store continues the chain from the stored head
    st2 = Store(str(tmp_path / "b.db"))
    st2.audit("u", "x", {}, "2026-01-01")
    st3 = Store(str(tmp_path / "b.db"))
    st3.audit("u", "y", {}, "2026-01-02")
    assert st3.verify_chain()["ok"] and st3.verify_chain()["checked"] == 2


def test_audit_chain_upgrades_an_old_database(tmp_path):
    db = str(tmp_path / "old.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE audit_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL, "
                "body TEXT NOT NULL, created_at TEXT NOT NULL)")
    con.execute("INSERT INTO audit_log(actor,action,body,created_at) VALUES ('u','old','{}','2025-01-01')")
    con.commit()
    con.close()
    st = Store(db)
    st.audit("u", "new", {}, "2026-01-01")
    v = st.verify_chain()
    assert v["ok"] and v["legacy_unchained"] == 1 and v["checked"] == 1


def test_audit_verify_endpoint(client):
    c, eng = client
    eng.store.audit("admin", "rule.create", {"x": 1}, "2026-01-01")
    assert c.get("/v1/audit/verify", headers=H("emp")).status_code == 403
    r = c.get("/v1/audit/verify", headers=H("auditor")).json()
    assert r["audit_log"]["ok"] and r["decisions"]["ok"]


def test_one_server_per_database_file(tmp_path):
    db = str(tmp_path / "lease.db")
    a = Store(db)
    a.acquire_writer_lease()
    with pytest.raises(RuntimeError, match="another Provenance process"):
        Store(db).acquire_writer_lease()
    a._lease.close()


# ---------------------------------------------------------------- rate limits
def test_rate_limit_on_questions(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("PROVENANCE_RATE_ASK", "2/60")
    q = {"question": "What is the laptop refresh cycle?"}
    assert c.post("/v1/ask", headers=H("emp"), json=q).status_code == 200
    assert c.post("/v1/ask", headers=H("emp"), json=q).status_code == 200
    r = c.post("/v1/ask", headers=H("emp"), json=q)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert c.post("/v1/ask", headers=H("alice"), json=q).status_code == 200   # per user


# ---------------------------------------------------------------- exchange rates
def test_unknown_currency_is_not_treated_as_dollars(monkeypatch):
    from types import SimpleNamespace

    from provenance.judge import HeuristicJudge
    from provenance.normalize import Value
    side = lambda raw, unit: SimpleNamespace(val=Value("money", 1000.0, unit, "day", raw), span=SpanRef("v", 0, len(raw), raw))
    a, b = side("1000 JPY", "JPY"), side("$1000", "USD")
    j = HeuristicJudge()
    v = j.judge(a, b)
    assert v.relation == "compatible" and "no exchange rate for JPY" in v.reasons[0]
    monkeypatch.setenv("PROVENANCE_FX_RATES", '{"as_of": "2026-11-30", "USD": 1, "JPY": 0.0066}')
    v = j.judge(a, b)
    assert v.relation == "conflict" and "2026-11-30" in v.reasons[0]


# ---------------------------------------------------------------- external evaluation
def test_external_evaluation_scores_a_labelled_folder(tmp_path):
    from provenance.benchmark.external import evaluate_folder, report_markdown
    docs = tmp_path / "docs"
    docs.mkdir()
    fm = "---\nowner_team: IT\nowner_ids: [bob]\neffective_date: {d}\n---\n"
    (docs / "a.md").write_text(fm.format(d="2026-01-01") + "# A\n\n## Hardware\n\nThe laptop refresh cycle is 3 years.\n", encoding="utf-8")
    (docs / "b.md").write_text(fm.format(d="2026-02-01") + "# B\n\n## Hardware\n\nThe laptop refresh cycle is 5 years.\n"
                               "Our coffee budget feels endless.\n", encoding="utf-8")
    (tmp_path / "labels.yaml").write_text(
        "as_of: 2026-12-01\nusers: [{id: bob, team: IT}]\n"
        "conflicts:\n"
        "  - {id: c1, type: value, a: {doc: a, quote: 'The laptop refresh cycle is 3 years.'}, b: {doc: b, quote: 'The laptop refresh cycle is 5 years.'}}\n"
        "  - {id: c2, type: value, a: {doc: a, quote: 'The laptop refresh cycle is 3 years.'}, b: {doc: b, quote: 'Our coffee budget feels endless.'}}\n",
        encoding="utf-8")
    r = evaluate_folder(tmp_path)
    assert (r["tp"], r["fn"], r["fp"]) == (1, 1, 0) and r["recall"] == 0.5
    assert r["misses"][0]["label"] == "c2" and "no claim extracted" in report_markdown(r)
    (tmp_path / "labels.yaml").write_text("conflicts:\n  - {id: x, a: {doc: a, quote: 'not there'}, b: {doc: b, quote: 'x'}}\n",
                                          encoding="utf-8")
    with pytest.raises(ValueError, match="quote not found"):
        evaluate_folder(tmp_path)


def test_handwritten_set_is_well_formed():
    """Every quote in the committed hand-written set exists in its document; the run itself is reported, not gated."""
    from provenance.benchmark.external import evaluate_folder
    root = Path(__file__).resolve().parent.parent / "evaluation" / "handwritten-v1"
    r = evaluate_folder(root)
    assert r["documents"] == 14 and not r["failed_documents"] and r["labels"]["conflicts"] == 18
