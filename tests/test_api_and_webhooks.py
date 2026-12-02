"""HTTP API and signed webhooks."""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from provenance import api
from provenance.qa import Answerer
from provenance.webhooks import Dispatcher, Subscription, sign, verify

from .conftest import find, load_all, make_engine


@pytest.fixture
def client():
    eng = load_all(make_engine())
    api.STATE.engine = eng
    api.STATE.answerer = Answerer(eng)
    api.STATE.dispatcher = Dispatcher(eng.store)
    api.STATE.quality = None
    return TestClient(api.app), eng


H = lambda uid: {"Authorization": f"Bearer {uid}"}


def test_auth_and_roles(client):
    c, _ = client
    assert c.get("/v1/me").status_code == 401
    assert c.get("/v1/me", headers=H("alice")).json()["id"] == "alice"
    assert c.get("/v1/suppression-rules", headers=H("alice")).status_code == 403
    assert c.get("/v1/exports/decisions", headers=H("alice")).status_code == 403


def test_inbox_detail_and_decision_flow(client):
    c, eng = client
    box = c.get("/v1/owners/me/inbox", headers=H("alice")).json()
    assert box["conflicts"]
    cid = find(eng, "meal", "$75 per day", "USD 60 daily")[0].id
    assert c.get(f"/v1/conflicts/{cid}", headers=H("carol")).status_code == 403
    detail = c.get(f"/v1/conflicts/{cid}", headers=H("alice")).json()
    assert detail["a"]["span"] and detail["b"]["span"]
    r = c.post(f"/v1/conflicts/{cid}/decisions", headers=H("alice"), json={"action": "retire_one_side", "reason": ""})
    assert r.status_code == 422
    r = c.post(f"/v1/conflicts/{cid}/decisions", headers=H("alice"),
               json={"action": "retire_one_side", "reason": "old handbook text", "target_claim": detail["a"]["claim_id"]})
    assert r.status_code == 200 and r.json()["conflict"]["state"] == "decided"
    csv = c.get("/v1/exports/decisions?format=csv", headers=H("auditor"))
    assert csv.status_code == 200 and "retire_one_side" in csv.text


def test_ask_endpoint_shows_conflict(client):
    c, _ = client
    a = c.post("/v1/ask", headers=H("emp"), json={"question": "What is the laptop refresh cycle?"}).json()
    assert a["conflict"] and a["verified"] and "disagree" in a["text"]


def test_ingest_requires_owner_and_detects_new_conflict(client):
    c, eng = client
    src = c.post("/v1/sources", headers=H("alice"), json={"title": "Hotel Rules", "owner_team": "", "owner_ids": []})
    assert src.status_code == 422  # unowned sources block indexing
    src = c.post("/v1/sources", headers=H("alice"), json={"title": "Hotel Rules", "owner_team": "People Ops", "owner_ids": ["alice"]}).json()
    assert c.post("/v1/documents", headers=H("bob"), json={"source_id": src["id"], "content": "x"}).status_code == 403
    r = c.post("/v1/documents", headers=H("alice"), json={"source_id": src["id"], "effective_date": "2026-11-01",
                                                          "content": "# Hotel Rules\n\n## Caps\n\nThe hotel nightly rate cap is $300 per night.\n"}).json()
    assert r["conflicts_created"] == 1


def test_timeline_and_entities(client):
    c, _ = client
    ents = c.get("/v1/entities?q=laptop", headers=H("bob")).json()
    assert ents[0]["id"] == "laptop"
    t = c.get("/v1/entities/laptop/timeline", headers=H("bob")).json()
    assert any(x["redacted"] for x in t["claims"])


def test_rules_endpoint_and_events(client):
    c, eng = client
    r = c.post("/v1/suppression-rules", headers=H("admin"), json={"pattern": "ledger"}).json()
    assert r["suppressed"] >= 1
    rid = r["rule"]["id"]
    assert c.delete(f"/v1/suppression-rules/{rid}", headers=H("admin")).json()["reopened"] == r["suppressed"]
    assert c.get("/v1/events", headers=H("admin")).json()


def test_webhook_signature_roundtrip():
    body = b'{"x":1}'
    ts = str(int(time.time()))
    sig = sign("s" * 16, ts, body)
    assert verify("s" * 16, ts, body, sig)
    assert not verify("s" * 16, ts, body + b" ", sig)
    assert not verify("s" * 16, str(int(time.time()) - 10_000), body, sig)


def test_webhook_retries_with_backoff_then_succeeds():
    eng = load_all(make_engine())
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        assert verify("k" * 16, req.headers["X-Provenance-Timestamp"], req.content, req.headers["X-Provenance-Signature"])
        return httpx.Response(503 if len(calls) < 3 else 200)

    sleeps = []
    d = Dispatcher(eng.store, httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleeps.append)
    d.subscribe(Subscription("w", "https://hooks.example/x", "k" * 16, events=["conflict.created"]))
    out = d.pump()
    assert out[0].ok and out[0].attempts == 3
    assert sleeps[1] > sleeps[0]  # exponential
    assert json.loads(calls[-1].content)["type"] == "conflict.created"


def test_agent_platform_and_metrics_endpoints(client, tmp_path):
    from provenance.platform.agent import Agent
    from provenance.platform.config import Settings
    from provenance.platform.sql_agent import build_demo_warehouse
    c, eng = client
    api.STATE.agent = Agent(eng, api.STATE.answerer, Settings(llm="none", tavily_key=""), llm=None,
                            warehouse=str(build_demo_warehouse(tmp_path / "wh.db")))
    r = c.post("/v1/agent/ask", headers=H("emp"), json={"question": "How many employees are in the EU?"}).json()
    assert r["routes"] == ["sql"] and r["verified"] and r["citations"][0]["kind"] == "sql"
    r = c.post("/v1/agent/ask", headers=H("emp"), json={"question": "What is the laptop refresh cycle?"}).json()
    assert r["conflict"] and "disagree" in r["answer"]
    p = c.get("/v1/platform", headers=H("admin")).json()
    assert p["store"] == "Store" and p["sql_agent"]
    m = c.get("/metrics")
    assert m.status_code == 200 and "provenance_documents_ingested_total" in m.text
