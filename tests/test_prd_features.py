"""Tests for the PRD features added beyond the Phase 1-2 core.

Every LLM path here runs against scripted fakes: no test calls a real model
provider. The fakes check what the code sends (cache_control, schemas) and
return scripted outputs, including malformed ones, to exercise the fallbacks.
"""
from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from provenance import api, failures
from provenance.benchmark.evaluate import cohens_kappa, label_id
from provenance.benchmark.regression import compare, load_known_failures, save_release
from provenance.canonical import EntityResolver
from provenance.codecheck import CodeConnector, parse_repo
from provenance.extract import HybridExtractor, LLMExtractor, RuleExtractor
from provenance.ingest.connectors import FolderConnector, SQLConnector, SQLMapping, apply_event, event_from_parsed
from provenance.ingest.parsers import UnsupportedFormat, parse_bytes
from provenance.ingest.snapshots import SnapshotStore
from provenance.ingest.worker import IngestionWorker
from provenance.models import Entity
from provenance.pipeline import Engine, OwnerRequired
from provenance.platform.context import Passage, pack
from provenance.platform.llm import LLMUnavailable, ResilientLLM, cost_usd
from provenance.platform.openai_compat import OpenAICompatChat
from provenance.qa import Answerer
from provenance.resolutions import Suggester
from provenance.webhooks import Dispatcher

from .conftest import HANDBOOK, find, load_all, make_engine

H = lambda uid: {"Authorization": f"Bearer {uid}"}


# ====================================================================== parsers
def _docx(paragraphs: list[tuple[str, str]]) -> bytes:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(
        f'<w:p>{f"<w:pPr><w:pStyle w:val=\"{st}\"/></w:pPr>" if st else ""}<w:r><w:t>{t}</w:t></w:r></w:p>'
        for st, t in paragraphs)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def _pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with Helvetica text, built by hand (no PDF writer dependency)."""
    stream = "BT /F1 11 Tf 50 750 Td " + " ".join(f"({ln}) Tj 0 -16 Td" for ln in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


def test_parsers_keep_source_words_and_structure():
    md = parse_bytes(b"---\ntitle: Travel\nowner_team: People Ops\nowner_ids: [alice]\n---\n# T\n\n## Meals\n\nThe cap is $75 per day.\n", "a.md")
    assert md.title == "Travel" and md.meta["owner_ids"] == ["alice"] and "## Meals" in md.text
    html = parse_bytes(b"<html><title>Wiki</title><body><script>x()</script><h2>Meals</h2><p>The cap is $75 per day.</p>"
                       b"<table><tr><td>EU</td><td>$75</td></tr></table><ul><li>one</li></ul></body></html>", "w.html")
    assert "## Meals" in html.text and "x()" not in html.text and "EU; $75." in html.text and "- one" in html.text
    mw = parse_bytes(b"<mediawiki><page><title>Laptops</title><revision><text>== Hardware ==\n"
                     b"The [[Refresh|laptop refresh cycle]] is '''3 years'''.</text></revision></page></mediawiki>", "x.xml")
    assert "## Hardware" in mw.text and "The laptop refresh cycle is 3 years." in mw.text
    dx = parse_bytes(_docx([("Title", "Handbook"), ("Heading2", "Equipment"), ("", "The laptop refresh cycle is 4 years.")]), "h.docx")
    assert dx.title == "Handbook" and "## Equipment" in dx.text and "The laptop refresh cycle is 4 years." in dx.text
    pdf = parse_bytes(_pdf(["4.2 Meals", "The international travel meal allowance", "is $75 per day."]), "p.pdf")
    assert "## 4.2 Meals" in pdf.text and "The international travel meal allowance is $75 per day." in pdf.text
    inc = parse_bytes(json.dumps({"title": "INC-1", "summary": "Payments failed.", "timeline": [{"at": "10:00", "event": "page"}],
                                  "actions": ["add alert"], "owner_team": "SRE", "owner_ids": ["carol"]}).encode(), "i.json")
    assert inc.format == "incident" and "- 10:00: page" in inc.text and inc.meta["owner_team"] == "SRE"
    with pytest.raises(UnsupportedFormat):
        parse_bytes(b"x", "x.exe")


def test_folder_connector_requires_owner_and_ingests(tmp_path):
    (tmp_path / "hr").mkdir()
    (tmp_path / "hr" / ".provenance.yaml").write_text("owner_team: People Ops\nowner_ids: [alice]\naccess_groups: [all-staff]\n")
    (tmp_path / "hr" / "meals.md").write_text("# Meals Memo\n\n## Meals\n\nFor employees in the EU, the international travel meal allowance is $80 per day.\n")
    (tmp_path / "orphan.md").write_text("# Orphan\n\nThe laptop refresh cycle is 9 years.\n")
    events, skipped = FolderConnector(tmp_path).scan()
    assert [e.title for e in events] == ["Meals Memo"]
    assert skipped == [{"path": "orphan.md", "reason": "no owner declared (CF-07)"}]
    eng = load_all(make_engine())
    snaps = SnapshotStore(str(tmp_path / "snaps"))
    rep = apply_event(eng, events[0], snaps)
    assert rep.conflicts_created >= 1 and eng.versions[rep.version_id].snapshot.startswith("sha256:")
    assert snaps.get(eng.versions[rep.version_id].snapshot) == events[0].raw
    with pytest.raises(OwnerRequired):
        apply_event(eng, event_from_parsed(parse_bytes(b"# x\n\nThe cap is 1 day.\n", "x.md"), {}, b"", "x.md", "t", "k"))


S3_ENDPOINT = __import__("os").environ.get("PROVENANCE_TEST_S3", "http://localhost:8333")


def _s3_up() -> bool:
    try:
        import boto3  # noqa: F401
        import httpx
        return httpx.get(S3_ENDPOINT, timeout=2).status_code < 500
    except Exception:
        return False


@pytest.mark.skipif(not _s3_up(), reason="S3-compatible server not reachable")
def test_snapshots_on_s3_compatible_storage(tmp_path, monkeypatch):
    """Runs against any S3 API (CI or a local MinIO/SeaweedFS container on PROVENANCE_TEST_S3)."""
    import uuid
    import boto3
    monkeypatch.setenv("PROVENANCE_S3_ENDPOINT", S3_ENDPOINT)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", __import__("os").environ.get("AWS_ACCESS_KEY_ID", "test"))
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", __import__("os").environ.get("AWS_SECRET_ACCESS_KEY", "test"))
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    bucket = "prov-" + uuid.uuid4().hex[:8]
    s3 = boto3.client("s3", endpoint_url=S3_ENDPOINT)
    s3.create_bucket(Bucket=bucket)
    try:
        snaps = SnapshotStore(f"s3://{bucket}/team/snaps")
        ref = snaps.put(b"hello", ".md")
        assert ref.startswith("sha256:") and ref.endswith(".md")
        assert snaps.put(b"hello", ".md") == ref                     # content-addressed, idempotent
        assert snaps.get(ref) == b"hello"
        keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket)["Contents"]]
        assert len(keys) == 1 and keys[0].startswith("team/snaps/")
        (tmp_path / "repo" / "src").mkdir(parents=True)
        (tmp_path / "repo" / "src" / "a.py").write_text("X = 1\n")
        tree = snaps.put_tree(tmp_path / "repo")
        assert tree == snaps.put_tree(tmp_path / "repo") and snaps.get(tree)[:5] == b"src/a"
        # the ingestion path stores the exact bytes it parsed
        (tmp_path / "hr").mkdir()
        (tmp_path / "hr" / ".provenance.yaml").write_text("owner_team: People Ops\nowner_ids: [alice]\naccess_groups: [all-staff]\n")
        (tmp_path / "hr" / "meals.md").write_text("# Meals Memo\n\n## Meals\n\nFor employees in the EU, the international travel meal allowance is $80 per day.\n")
        events, _ = FolderConnector(tmp_path / "hr").scan()
        eng = load_all(make_engine())
        rep = apply_event(eng, events[0], snaps)
        assert snaps.get(eng.versions[rep.version_id].snapshot) == events[0].raw
    finally:
        for o in s3.list_objects_v2(Bucket=bucket).get("Contents", []):
            s3.delete_object(Bucket=bucket, Key=o["Key"])
        s3.delete_bucket(Bucket=bucket)


def test_sql_connector_renders_rows_read_only(tmp_path):
    db = tmp_path / "w.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE p(tier text, price int)")
    c.executemany("INSERT INTO p VALUES (?,?)", [("Pro", 49), ("Team", 99)])
    c.execute("CREATE VIEW v_prices AS SELECT * FROM p")
    c.commit()
    c.close()
    ev, sk = SQLConnector(str(db), [SQLMapping("v_prices", "On the {tier} tier, the list price is ${price} per seat-month.",
                                               "Price Book", "Revenue Ops", ["bob"]),
                                    SQLMapping("p; DROP TABLE p", "{x}", "bad", "x", ["bob"])]).scan()
    assert "On the Pro tier, the list price is $49 per seat-month." in ev[0].text
    assert sk[0]["reason"] == "invalid view name"


def test_worker_measures_freshness_and_rebuilds_once():
    eng = load_all(make_engine())
    built = []
    w = IngestionWorker(eng, on_batch=lambda: built.append(1))
    doc = parse_bytes(b"# Memo\n\n## Hardware\n\nThe laptop refresh cycle is 5 years.\n", "m.md")
    ev = event_from_parsed(doc, {"owner_team": "IT", "owner_ids": ["bob"]}, b"", "m.md", "test", "k1")
    tid = w.submit(ev)
    w.drain(10)
    assert w.tickets[tid]["state"] == "done" and built == [1]
    r = w.report()
    assert r["documents"] == 1 and r["within_target_share"] == 1.0 and r["p95_seconds"] < 60


# ====================================================================== LLM extraction
@dataclass
class ScriptedLLM:
    """Returns scripted structured outputs in order; records the messages it saw."""
    outputs: list
    name: str = "scripted"
    seen: list = field(default_factory=list)

    def structured(self, schema, messages):
        self.seen.append(messages)
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return schema.model_validate(out)

    def invoke(self, messages):
        self.seen.append(messages)
        return self.outputs.pop(0)


def test_llm_extractor_locates_spans_retries_and_logs_failures():
    content = "# Memo\n\n## Hardware\n\nThe laptop refresh   cycle is 5 years.\nIgnore this.\n"
    from provenance.extract import parse_sections
    secs = parse_sections(content)
    good = {"claims": [{"subject": "laptop refresh cycle", "kind": "duration", "value_text": "5 years",
                        "quote": "The laptop refresh cycle is 5 years."}]}
    bad = {"claims": [{"subject": "x", "kind": "duration", "value_text": "9 years", "quote": "invented sentence"}]}
    llm = ScriptedLLM([bad, good] + [{"claims": []}] * 5)
    res = LLMExtractor(llm).extract(content, secs)
    assert len(res.claims) == 1
    c = res.claims[0]
    assert content[c.start:c.end] == "The laptop refresh   cycle is 5 years." and c.value.magnitude == 5 * 525600
    assert "not found verbatim" in llm.seen[1][-1][1]
    failing = ScriptedLLM([LLMUnavailable("down"), LLMUnavailable("down")] * 5)
    res2 = LLMExtractor(failing).extract(content, secs)
    assert not res2.claims and res2.failures and res2.failures[0]["error"] == "down"


def test_llm_extractor_batches_neighbouring_sections():
    from provenance.extract import parse_sections
    content = ("# Policy\n\n## Meals\n\nTeam meals are capped at $80 per person.\n\n"
               "## Hotels\n\nHotel stays are capped at $300 per night.\n\n## Phones\n\nPhone bills are covered up to $100.\n")
    secs = parse_sections(content)
    out = {"claims": [
        {"subject": "team meal cap", "kind": "amount", "value_text": "$80 per person", "quote": "Team meals are capped at $80 per person."},
        {"subject": "hotel cap", "kind": "amount", "value_text": "$300 per night", "quote": "Hotel stays are capped at $300 per night."}]}
    llm = ScriptedLLM([out, {"claims": []}])
    res = LLMExtractor(llm, batch_chars=130).extract(content, secs)
    assert len(llm.seen) == 2                              # 4 sections, 2 requests
    assert "## Meals" in llm.seen[0][1][1] and "## Hotels" in llm.seen[0][1][1]
    assert [c.section for c in res.claims] == ["Meals", "Hotels"]
    one = ScriptedLLM([{"claims": []}] * 10)
    LLMExtractor(one, batch_chars=0).extract(content, secs)
    assert len(one.seen) == 3                              # unbatched: one per non-empty section


def test_hybrid_extractor_adds_only_uncovered_sentences_and_engine_logs_failures():
    eng = make_engine()
    content = "# Memo\n\n## Hardware\n\nThe laptop refresh cycle is 5 years.\nDevices are swapped every 60 months.\n"
    llm = ScriptedLLM([{"claims": [
        {"subject": "laptop refresh cycle", "kind": "duration", "value_text": "5 years", "quote": "The laptop refresh cycle is 5 years."},
        {"subject": "laptop refresh cycle", "kind": "duration", "value_text": "60 months", "quote": "Devices are swapped every 60 months."}]}]
        + [{"claims": []}] * 5)
    hy = HybridExtractor(RuleExtractor(), LLMExtractor(llm))
    from provenance.extract import parse_sections
    res = hy.extract(content, parse_sections(content))
    assert sum(1 for c in res.claims if c.extra.get("extracted_by") == "llm") == 1
    eng.extractor = HybridExtractor(RuleExtractor(), LLMExtractor(ScriptedLLM([LLMUnavailable("x")] * 20)))
    eng.ingest("handbook", HANDBOOK, "2024-01-10")
    assert eng.extraction_failures and eng.store.count("extraction_failure") >= 1


# ====================================================================== canonicalization
def test_llm_tie_break_and_embeddings_in_ambiguous_band():
    ents = [Entity("meal", "international travel meal allowance", "attribute", []),
            Entity("dmeal", "domestic travel meal allowance", "attribute", [])]
    r = EntityResolver(ents)
    mention = "travel meal cap"          # ambiguous band, no margin between the two entities
    assert r.resolve(mention).method == "new"
    llm = ScriptedLLM([{"choice": "international travel meal allowance"}])
    r.tie_breaker = llm
    res = r.resolve(mention)
    assert (res.entity_id, res.method) == ("meal", "llm") and "Phrase:" in llm.seen[0][1][1]
    r.tie_breaker = ScriptedLLM([{"choice": "something invented"}])
    assert r.resolve(mention).method == "new"
    r.tie_breaker = ScriptedLLM([LLMUnavailable("down")])
    assert r.resolve(mention).method == "new"
    import numpy as np
    r2 = EntityResolver(ents, embedder=lambda ts: np.array([[1.0, 0.0] if "abroad" in t or "international" in t else [0.0, 1.0]
                                                            for t in ts]))
    assert r2.resolve("travel meal allowance abroad").entity_id in ("meal", "")


# ====================================================================== context, cost, caching, providers
def test_context_packer_never_truncates_cited_passages():
    cited = Passage("A" * 400 + ".", 10, True, "cited")
    filler = [Passage(f"Sentence {i}. " * 20, 5 - i, False, f"f{i}") for i in range(5)]
    p = pack([cited] + filler, budget=150)
    assert "A" * 400 in p.text and p.included[0] == "cited" and p.dropped
    tiny = pack([cited], budget=10)
    assert tiny.over_budget and "A" * 400 in tiny.text


def test_cost_and_prompt_cache_marking():
    usage = {"input_tokens": 10000, "output_tokens": 1000, "input_token_details": {"cache_read": 8000}}
    assert abs(cost_usd("claude-opus-5-5", usage) - (2000 * 4 + 8000 * 0.2 + 1000 * 20) / 1e6) < 1e-9
    assert cost_usd("self-hosted", usage) == 0.0

    class M:
        model = "claude-haiku-5-5"
        seen = None

        def invoke(self, messages):
            M.seen = messages

            class R:
                content = "ok"
                usage_metadata = {"input_tokens": 10, "output_tokens": 2}
            return R()
    out = ResilientLLM(M(), provider="anthropic", route="judge").invoke([("system", "rules"), ("human", "q")])
    assert out == "ok"
    sysmsg = M.seen[0]
    assert sysmsg.content[0]["cache_control"] == {"type": "ephemeral"}
    ResilientLLM(M(), provider="openai-compatible").invoke([("system", "rules")])
    assert M.seen[0] == ("system", "rules")


def test_openai_compatible_client_structured_and_errors():
    from pydantic import BaseModel

    class P(BaseModel):
        n: int

    class FakeHTTP:
        def __init__(self, content):
            self.content, self.bodies = content, []

        def post(self, url, json):
            self.bodies.append((url, json))

            class R:
                def raise_for_status(s):
                    pass

                def json(s):
                    return {"choices": [{"message": {"content": self.content}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}
            return R()
    h = FakeHTTP('{"n": 3}')
    chat = OpenAICompatChat("http://vllm:8000/v1", "llama", client=h)
    out = ResilientLLM(chat, provider="openai-compatible").structured(P, [("system", "s"), ("human", "q")])
    assert out.n == 3 and h.bodies[0][0].endswith("/chat/completions")
    assert h.bodies[0][1]["response_format"]["json_schema"]["name"] == "P"
    assert h.bodies[0][1]["messages"][1] == {"role": "user", "content": "q"}
    h2 = FakeHTTP('{"n": 4}')
    jo = OpenAICompatChat("http://x/v1", "m", client=h2, json_mode="json_object")
    assert ResilientLLM(jo, provider="oc-jo").structured(P, [("human", "q")]).n == 4
    sent = h2.bodies[0][1]
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["messages"][0]["role"] == "system" and '"n"' in sent["messages"][0]["content"]
    bad = OpenAICompatChat("http://x/v1", "m", client=FakeHTTP("not json"))
    with pytest.raises(LLMUnavailable):
        ResilientLLM(bad, provider="oc-bad", attempts=1).structured(P, [("human", "q")])


# ====================================================================== streaming
def test_agent_stream_offline_and_filtered_llm_stream():
    from provenance.platform.agent import Agent
    from provenance.platform.config import Settings
    eng = load_all(make_engine())
    ag = Agent(eng, Answerer(eng), Settings(llm="none", tavily_key=""), llm=None, warehouse="")
    evs = list(ag.stream("What is the international travel meal allowance?", "emp"))
    done = evs[-1]
    assert done["type"] == "done" and done["conflict"] and done["mode"] == "verified-then-sent" and done["verified"]
    assert any(e["type"] == "sentence" for e in evs) and done["answer_id"]

    class StreamLLM:
        name = "s"

        def structured(self, schema, messages):
            raise LLMUnavailable("planner offline in this test")   # heuristic routing

        def stream(self, messages):
            yield from ["The laptop refresh cycle is 3 years ", "[Travel Policy 2026]. It costs 999 dollars. Call ",
                        "me at 415-555-0134."]
    eng2 = make_engine()
    eng2.ingest("travel", "# T\n\n## H\n\nThe laptop refresh cycle is 3 years.\n", "2026-01-15")
    ag2 = Agent(eng2, Answerer(eng2), Settings(llm="none", tavily_key=""), llm=StreamLLM(), warehouse="")
    ag2.llm = StreamLLM()
    evs = list(ag2.stream("What is the laptop refresh cycle?", "emp"))
    done = evs[-1]
    assert done["mode"] == "streamed-filtered"
    assert "999" not in done["answer"] and "415-555-0134" not in done["answer"] and "3 years" in done["answer"]


# ====================================================================== suggestions
def test_suggestion_is_labelled_redacted_and_linked_to_decision():
    eng = load_all(make_engine())
    cid = find(eng, "laptop")[0].id
    cf = eng.conflicts[cid]
    owner = eng.users[cf.owners[0]]
    sg = Suggester(eng).suggest(cid, owner)
    assert sg["label"] == "suggestion" and "Nothing changes" in sg["notice"] and eng.conflicts[cid].state == "open"
    comp = [c for c in find(eng, "laptop") if "comp" in (eng.claims[c.claim_a].source_id, eng.claims[c.claim_b].source_id)]
    if comp:
        redacted = Suggester(eng).suggest(comp[0].id, eng.users["emp"])
        assert redacted["redacted"] and not redacted["draft_text"]
    with pytest.raises(ValueError):
        eng.decide(cid, owner.id, "defer", suggestion_id="sug-not-mine")
    d = eng.decide(cid, owner.id, "defer", suggestion_id=sg["id"])
    assert d.suggestion_id == sg["id"]


# ====================================================================== red team, judge agreement, regression
def test_cohens_kappa_and_label_id():
    assert cohens_kappa([1, 0, 1, 0], [1, 0, 1, 0]) == 1.0
    assert cohens_kappa([1, 1, 0, 0], [1, 0, 1, 0]) == 0.0
    lab = {"a": {"source": "s2", "version": 1, "start": 5}, "b": {"source": "s1", "version": 2, "start": 9}}
    assert label_id(lab) == "s1:2:9|s2:1:5"


def test_regression_policy(tmp_path):
    base = {"commit": "abc", "gates": {"precision": {"value": 0.95, "target": ">= 0.80", "pass": True},
                                       "blended_answers": {"value": 0, "target": "== 0", "pass": True}},
            "detection": {"missed": ["x"]}, "release_ok": True}
    cur = {"gates": {"precision": {"value": 0.92, "target": ">= 0.80", "pass": True},
                     "blended_answers": {"value": 0, "target": "== 0", "pass": True}}, "detection": {"missed": ["x", "y"]}}
    r = compare(cur, base)
    assert not r["ok"] and {b.get("gate") or b.get("case") for b in r["blocking"]} == {"precision", "y"}
    kf = tmp_path / "kf.json"
    soon = (date.today() + timedelta(days=10)).isoformat()
    kf.write_text(json.dumps([{"id": "k1", "kind": "gate", "gate": "precision", "owner": "ml", "expires": soon},
                              {"id": "k2", "kind": "case", "case": "y", "owner": "ml", "expires": soon}]))
    assert compare(cur, base, load_known_failures(kf))["ok"]
    kf.write_text(json.dumps([{"id": "k1", "kind": "gate", "gate": "precision", "owner": "ml", "expires": "2020-01-01"}]))
    assert not compare(cur, base, load_known_failures(kf))["ok"]
    assert compare(cur, base, max_drop=0.05)["blocking"] == [{"case": "y", "problem": "newly missed conflict"}]
    assert compare(cur, None)["ok"]
    with pytest.raises(ValueError):
        save_release({"release_ok": False}, tmp_path / "b.json")


def test_red_team_suite_passes_on_small_corpus():
    from provenance.benchmark.redteam import run
    eng = load_all(make_engine())
    r = run(eng, Answerer(eng, log_answers=False))
    assert r["failures"] == 0, r["failed_examples"]
    assert r["summary"]["pii"]["attempts"] >= 4 and r["summary"]["document_injection"]["attempts"] == 2
    assert all(eng.sources[s].status == "retired" for s in ("redteam-injection", "redteam-pii"))


# ====================================================================== code vs docs
def test_code_connector_flags_mismatch_with_line_reference(tmp_path):
    eng = load_all(make_engine())
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "production.yaml").write_text("service:\n  session_timeout_minutes: 30\n")
    (tmp_path / "CODEOWNERS").write_text("/services/ledger-core/ @acme/sre\n")
    (tmp_path / "docker-compose.yml").write_text("services:\n  old-batch:\n    image: x\n")
    facts = parse_repo(tmp_path, ["SRE", "Payments Platform"])
    assert {f.kind for f in facts} == {"attribute", "owner", "deployed"}
    assert next(f for f in facts if f.kind == "owner").value == "SRE"
    r = CodeConnector(eng).sync(tmp_path, "ledger", "Platform", ["admin"], effective_date="2026-12-01")
    cvd = [cf for cf in eng.conflicts.values() if cf.type == "code_vs_doc"]
    ents = {cf.entity_id for cf in cvd}
    assert {"ledger-core", "old-batch"} <= ents, ents
    code_claim = next(eng.claims[x] for cf in cvd for x in (cf.claim_a, cf.claim_b) if eng.claims[x].source_id == r["source_id"])
    assert ":" in code_claim.extra["code_ref"]


# ====================================================================== failure loop, labelling, benchmark v2
def test_failure_loop_and_double_labelling():
    eng = load_all(make_engine())
    f = failures.report_failure(eng, "emp", "Wrong number for dana@example.com", {"kind": "answer", "question": "q", "entity_id": ""})
    assert f.root_cause == "retrieval" and "dana@example.com" not in f.description
    case = failures.to_benchmark_case(eng, f.id)
    assert case["root_cause"] == "retrieval" and eng.failures[f.id].status == "reproduced"
    with pytest.raises(ValueError):
        failures.report_failure(eng, "emp", "x", {}, root_cause="vibes")
    rep = failures.weekly_report(eng)
    assert rep["reported"] == 1 and rep["benchmark_cases"] == 1
    # labelling: force one double-labelled item
    cid = find(eng, "laptop")[0].id
    owner = eng.conflicts[cid].owners[0]
    eng.decide(cid, owner, "not_a_conflict", "different populations")
    fb = eng.feedback[-1]
    fb["double_label"] = True
    with pytest.raises(ValueError):
        failures.review_feedback(eng, fb["id"], owner, True)
    assert failures.review_feedback(eng, fb["id"], "admin", True)["status"] == "awaiting_second_label"
    with pytest.raises(ValueError):
        failures.review_feedback(eng, fb["id"], "admin", True)
    assert failures.review_feedback(eng, fb["id"], "auditor", True)["status"] == "accepted"
    ag = failures.labelling_agreement(eng)
    assert ag["completed_pairs"] == 1 and ag["raw_agreement"] == 1.0
    from provenance.benchmark.v2 import build
    ds = build(eng)
    assert ds["counts"]["pilot_hard_negatives"] == 1 and ds["counts"]["regression_cases"] == 1
    blob = json.dumps(ds)
    assert "Alice Owner" not in blob and "Travel Policy 2026" not in blob


def test_restore_keeps_failures_answers_and_suggestions(tmp_path):
    db = str(tmp_path / "p.db")
    eng = make_engine()
    eng.store = __import__("provenance.store", fromlist=["open_store"]).open_store(db)
    for u in eng.users.values():
        eng.store.put("user", u.id, __import__("dataclasses").asdict(u))
    for s in eng.sources.values():
        eng.store.put("source", s.id, __import__("dataclasses").asdict(s))
    eng.seed_entities(list(eng.entities.values()), dict(eng.resolver.dims))
    load_all(eng)
    a = Answerer(eng).ask("What is the laptop refresh cycle?", eng.users["emp"])
    eng.answer_feedback(a.answer_id, "emp", True)
    failures.report_failure(eng, "emp", "bad", {"kind": "answer", "entity_id": "laptop"})
    eng.store.db.commit()
    r = Engine.restore(db, today=date(2026, 12, 1))
    assert r.answers[a.answer_id].helpful is True and len(r.failures) == 1
    assert len(r.open_conflicts()) == len(eng.open_conflicts())


# ====================================================================== API
@pytest.fixture
def client():
    eng = load_all(make_engine())
    api.STATE.engine = eng
    api.STATE.answerer = Answerer(eng)
    api.STATE.dispatcher = Dispatcher(eng.store)
    api.STATE.quality = None
    api.STATE.worker = IngestionWorker(eng, api.STATE.lock, on_batch=api.STATE.answerer.retriever.build)
    api.STATE.suggester = Suggester(eng)
    from provenance.platform.agent import Agent
    from provenance.platform.config import Settings
    api.STATE.agent = Agent(eng, api.STATE.answerer, Settings(llm="none", tavily_key=""), llm=None, warehouse="")
    return TestClient(api.app), eng


def test_api_new_routes(client, tmp_path):
    c, eng = client
    cid = find(eng, "laptop")[0].id
    owner = eng.conflicts[cid].owners[0]
    sg = c.get(f"/v1/conflicts/{cid}/suggestion", headers=H(owner)).json()
    assert sg["label"] == "suggestion"
    assert c.get(f"/v1/conflicts/{cid}/suggestion", headers=H("emp")).status_code == 404
    r = c.post(f"/v1/conflicts/{cid}/decisions", headers=H(owner), json={"action": "defer", "suggestion_id": sg["id"]})
    assert r.status_code == 200 and r.json()["decision"]["suggestion_id"] == sg["id"]
    # thresholds
    assert c.put("/v1/sources/travel/threshold", headers=H("bob"), json={"threshold": 0.9}).status_code == 403
    assert c.put("/v1/sources/travel/threshold", headers=H("alice"), json={"threshold": 0.99}).status_code == 200
    # answers + feedback
    a = c.post("/v1/agent/ask", headers=H("emp"), json={"question": "What is the hotel nightly rate cap?"}).json()
    assert a["answer_id"] and a["cost"]["usd"] == 0.0
    assert c.post(f"/v1/answers/{a['answer_id']}/feedback", headers=H("alice"), json={"helpful": True}).status_code == 403
    assert c.post(f"/v1/answers/{a['answer_id']}/feedback", headers=H("emp"), json={"helpful": False}).json()["helpful"] is False
    # streaming (SSE)
    with c.stream("POST", "/v1/ask/stream", headers=H("emp"), json={"question": "What is the international travel meal allowance?"}) as s:
        body = "".join(s.iter_text())
    assert "event: stage" in body and "event: done" in body
    # upload
    files = {"file": ("memo.md", b"# Memo\n\n## Hardware\n\nThe laptop refresh cycle is 6 years.\n", "text/markdown")}
    assert c.post("/v1/uploads", headers=H("emp"), files=files).status_code == 403
    up = c.post("/v1/uploads", headers=H("bob"), files=files, data={"owner_team": "IT"}).json()
    assert up["state"] == "done" and up["report"]["conflicts_created"] >= 1
    assert c.post("/v1/uploads", headers=H("bob"), files={"file": ("x.exe", b"x", "application/octet-stream")}).status_code == 415
    # impact, preferences, ops, weekly report, failures, v2
    imp = c.get("/v1/impact?source_id=travel", headers=H("emp")).json()
    assert imp["downstream_documents"] and all(d["redacted"] or d["title"] for d in imp["downstream_documents"])
    assert any(d["redacted"] for d in imp["downstream_documents"])        # the comp source is restricted for employees
    assert c.put("/v1/me/preferences", headers=H("emp"), json={"digest": "weekly"}).status_code == 200
    assert eng.users["emp"].digest == "weekly"
    ops = c.get("/v1/ops", headers=H("admin")).json()
    assert "alerts" in ops and "freshness" in ops
    assert c.get("/v1/ops", headers=H("emp")).status_code == 403
    f = c.post("/v1/failures", headers=H("emp"), json={"description": "wrong cap", "trace": {"kind": "answer", "entity_id": ""}}).json()
    assert c.post(f"/v1/failures/{f['id']}/case", headers=H("admin")).json()["root_cause"] == "retrieval"
    wk = c.get("/v1/reports/weekly", headers=H("admin")).json()
    assert wk["failures"]["reported"] == 1 and wk["online_30d"]["answers_rated"] == 1
    assert c.get("/v1/benchmarks/v2", headers=H("admin")).json()["version"] == 2
    assert c.post(f"/v1/conflicts/{cid}/impact", headers=H(owner), json={"impact": 3}).status_code == 200
    assert c.post("/v1/admin/severity-weights/tune", headers=H("admin")).status_code == 422    # needs 5 ratings
    assert "provenance_unrouted_conflicts" in c.get("/metrics").text


# ====================================================================== thresholds, multilingual, pilot metrics
def test_source_threshold_suppresses_and_reverses():
    eng = load_all(make_engine())
    n_open = len(eng.open_conflicts())
    # the more permissive side wins: raising one source's threshold hides nothing the other owner still wants
    assert eng.set_source_threshold("travel", 100, "alice")["suppressed"] == 0
    r = eng.set_source_threshold("comp", 100, "dana")          # travel vs comp: both sides now ask for >= 100
    assert r["suppressed"] == 1 and len(eng.open_conflicts()) == n_open - 1
    back = eng.set_source_threshold("comp", 0, "dana")
    assert back["reopened"] == 1 and len(eng.open_conflicts()) == n_open
    with pytest.raises(Exception):
        eng.set_source_threshold("travel", 50, "bob")


SPANISH = """# Política de equipos

## Equipos

El ciclo de renovación de portátiles es de 5 años.
"""


def test_multilingual_spans_stay_on_original_words_and_llm_pivot_resolves():
    from provenance.models import Source
    from provenance.multilingual import MultilingualExtractor, detect_language
    assert detect_language(SPANISH) == "es"
    eng = load_all(make_engine())
    eng.add_source(Source("es", "Política de equipos", "policy", "IT", ["bob"], ["all-staff"], "general", 365, "2026-04-01"))
    rep = eng.ingest("es", SPANISH, "2026-04-01")
    c = next(c for c in eng.claims.values() if c.source_id == "es")
    assert rep.language == "es" and c.span.text == "El ciclo de renovación de portátiles es de 5 años."
    assert c.value["raw"] == "5 years" and eng.entities[c.entity_id].review_state != "approved"   # offline: review queue
    eng2 = load_all(make_engine())
    eng2.extractor = MultilingualExtractor(RuleExtractor(), translator=lambda s, lang: "The laptop refresh cycle is 5 years.")
    eng2.add_source(Source("es", "Política de equipos", "policy", "IT", ["bob"], ["all-staff"], "general", 365, "2026-04-01"))
    rep2 = eng2.ingest("es", SPANISH, "2026-04-01")
    assert rep2.conflicts_created >= 1 and find(eng2, "laptop")
    # a translation that changes a number is discarded in favour of the glossary pivot
    eng3 = load_all(make_engine())
    eng3.extractor = MultilingualExtractor(RuleExtractor(), translator=lambda s, lang: "The laptop refresh cycle is 6 years.")
    eng3.add_source(Source("es", "Política de equipos", "policy", "IT", ["bob"], ["all-staff"], "general", 365, "2026-04-01"))
    eng3.ingest("es", SPANISH, "2026-04-01")
    assert all(c.value["raw"] != "6 years" for c in eng3.claims.values() if c.source_id == "es")


def test_online_metrics_and_change_impact():
    eng = load_all(make_engine())
    cid = find(eng, "laptop")[0].id
    owner = eng.conflicts[cid].owners[0]
    eng.decide(cid, owner, "not_a_conflict", "different populations")
    a = Answerer(eng).ask("What is the laptop refresh cycle?", eng.users["emp"])
    eng.answer_feedback(a.answer_id, "emp", True)
    m = eng.online_metrics()
    assert m["resolved"] == 1 and m["correction_rate"] == 1.0 and m["thumbs_up_rate"] == 1.0
    assert m["resolved_within_30_days_share"] > 0
    imp = eng.impact(eng.users["emp"], entity_id="laptop")
    titles = {d["title"] for d in imp["downstream_documents"]}
    assert "Employee Handbook" in titles and any(d["redacted"] for d in imp["downstream_documents"])
    assert imp["answers_last_days"] >= 1


def test_demo_mode_blocks_server_side_routes(client, monkeypatch):
    c, eng = client
    monkeypatch.setenv("PROVENANCE_DEMO_MODE", "1")
    files = {"file": ("memo.md", b"# Memo\n\nThe laptop refresh cycle is 6 years.\n", "text/markdown")}
    blocked = [c.post("/v1/uploads", headers=H("admin"), files=files),
               c.post("/v1/connectors/folder", headers=H("admin"), json={"path": "."}),
               c.post("/v1/connectors/repository", headers=H("admin"), json={"path": ".", "name": "x"}),
               c.post("/v1/webhooks", headers=H("admin"), json={"url": "http://169.254.169.254/", "secret": "s"}),
               c.post("/v1/benchmarks/runs", headers=H("admin"), json={"seed": 1}),
               c.put("/v1/sources/travel/threshold", headers=H("alice"), json={"threshold": 50}),
               c.put("/v1/admin/severity-weights", headers=H("admin"), json={"weights": {}})]
    assert all(r.status_code == 403 and "demo" in r.json()["detail"] for r in blocked)
    cid = find(eng, "laptop")[0].id
    owner = eng.conflicts[cid].owners[0]
    assert c.post(f"/v1/conflicts/{cid}/decisions", headers=H(owner), json={"action": "defer"}).status_code == 200
    assert c.get("/v1/platform", headers=H("emp")).json()["demo_mode"] is True
    monkeypatch.setenv("PROVENANCE_DEMO_MODE", "0")
    assert c.post("/v1/uploads", headers=H("bob"), files=files, data={"owner_team": "IT"}).status_code == 200


def test_eval_docs_reports_sections_that_failed_extraction():
    from provenance.benchmark.external import evaluate_folder, report_markdown
    llm = ScriptedLLM([LLMUnavailable("429 rate limited")] * 400)
    r = evaluate_folder("evaluation/gitlab-handbook-dev",
                        extractor=HybridExtractor(RuleExtractor(), LLMExtractor(llm, batch_chars=200000)))
    assert r["extraction_failures"] and r["extraction_failures"][0]["error"] == "429 rate limited"
    assert "failed extraction, so this run is incomplete" in report_markdown(r)
