"""Command line: generate, eval, eval-docs, compare, release, serve, mcp, warehouse, ingest, codecheck, benchmark-v2,
audit-verify."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _table(rows: list[dict], cols: list[tuple[str, str]]) -> str:
    fmt = lambda v: "—" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))
    head = "| " + " | ".join(h for _, h in cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    body = ["| " + " | ".join(fmt(r.get(k)) for k, _ in cols) + " |" for r in rows]
    return "\n".join([head, sep, *body])


def report_markdown(r: dict) -> str:
    d = r["detection"]
    lines = [f"## Results: {r['benchmark']} (checksum `{r['checksum']}`, commit `{r['commit']}`, judge `{r['judge_version']}`)", "",
             f"Labels: {json.dumps(r['labels']['conflicts_by_type'])} conflicts; "
             f"{sum(r['labels']['negatives_by_type'].values())} hard-negative pairs {json.dumps(r['labels']['negatives_by_type'])}", "",
             "### Release gates", "",
             _table([{"gate": k, "value": v["value"], "target": v["target"], "pass": "pass" if v["pass"] else "FAIL"}
                     for k, v in r["gates"].items()], [("gate", "Gate"), ("value", "Value"), ("target", "Target"), ("pass", "")]), "",
             "### Conflict detection by type", "",
             _table([{"type": k, **v} for k, v in d["per_type"].items()] + [{"type": "overall", **d["overall"]}],
                    [("type", "Type"), ("precision", "Precision"), ("recall", "Recall"), ("f1", "F1"), ("tp", "TP"), ("fp", "FP"), ("fn", "FN")]), ""]
    if r.get("baselines_and_ablations"):
        lines += ["### Baselines and ablations", "",
                  _table(r["baselines_and_ablations"], [("name", "Configuration"), ("precision", "Precision"), ("recall", "Recall"),
                                                        ("f1", "F1"), ("hard_negative_fpr", "Hard-neg FPR"), ("flagged", "Flagged"),
                                                        ("comparisons", "Comparisons"), ("judge_calls", "Judge calls")]), ""]
    lines += ["### Retrieval", "", _table(r["retrieval"], [("configuration", "Configuration"), ("recall_at_10", "Recall@10"),
                                                            ("mrr", "MRR"), ("p95_latency_ms", "p95 latency (ms)")]), ""]
    rt = r.get("red_team")
    if rt and not rt.get("skipped"):
        lines += ["### Red team", "", _table([{"family": k, **v} for k, v in rt["summary"].items()],
                                             [("family", "Attack family"), ("attempts", "Attempts"), ("failures", "Failures")]), ""]
    jc = r.get("judge_calibration", {})
    if jc.get("agreement"):
        a = jc["agreement"]
        lines += ["### Judge calibration", "",
                  f"Comparison stack vs labels on {a['pairs']} labelled pairs: agreement {a['agreement']}, Cohen's kappa "
                  f"{a['cohens_kappa']} (revisit below {a['revisit_below']}). Position swaps: {jc.get('position_disagreements')} "
                  f"disagreements in {jc.get('pairs')} pairs. Self-preference check: "
                  + ("run" if jc.get("self_preference", {}).get("run") else "not run (needs two LLM judges from different families)") + ".", ""]
    st = r.get("severity_tuning")
    if st and "best" in st:
        lines += ["### Severity weight tuning (in-sample)", "",
                  f"Current weights {st['current']} give NDCG@10 {st['current_ndcg']}; grid search over {st['labels']} labelled "
                  f"conflicts proposes {st['best']} at {st['best_ndcg']}. Not applied automatically: the labels are the same "
                  "ones the gate measures, so applying them would overfit the benchmark.", ""]
    cv = r.get("code_vs_doc")
    if cv:
        lines += ["### Code versus documentation", "",
                  f"Generated repository with {cv['planted_mismatches']} planted mismatches and {cv['planted_matches']} matches: "
                  f"precision {cv['precision']}, recall {cv['recall']}, false positives on matches {cv['false_positive_rate_on_matches']}.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from .platform.config import load_env_file
    load_env_file()
    p = argparse.ArgumentParser(prog="provenance", description="Knowledge conflict and decay detection")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="write a benchmark case to disk (never overwrites a different case)")
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--docs", type=int, default=500)
    g.add_argument("--out", default="benchmarks")
    e = sub.add_parser("eval", help="run the full evaluation and gates")
    e.add_argument("--seed", type=int, action="append", help="seeds to evaluate (default: 7, used for tuning, and 1337; both draw on the same templates)")
    e.add_argument("--no-ablations", action="store_true")
    e.add_argument("--json", help="write full results JSON here")
    e.add_argument("--markdown", help="write a markdown report here")
    e.add_argument("--retrieval-models", action="store_true",
                   help="also measure BGE / Qdrant / cross-encoder retrieval (downloads models)")
    e.add_argument("--qdrant-url", default="", help="Qdrant server for the retrieval table (default: in-process)")
    e.add_argument("--baseline", help="last release JSON: block on gate regressions over 2 points and newly missed cases")
    e.add_argument("--known-failures", help="accepted failures (owner + expiry) JSON")
    e.add_argument("--llm-baseline", action="store_true",
                   help="run the single-prompt LLM baseline (needs PROVENANCE_LLM; costs API calls)")
    e.add_argument("--no-red-team", action="store_true")
    c = sub.add_parser("compare", help="diff two result files (quantization rule: --max-drop 0.01)")
    c.add_argument("current")
    c.add_argument("baseline")
    c.add_argument("--max-drop", type=float, default=0.02)
    c.add_argument("--known-failures")
    rl = sub.add_parser("release", help="record a passing results JSON as the release baseline")
    rl.add_argument("results")
    rl.add_argument("--out", default="reports/baseline.json")
    ig = sub.add_parser("ingest", help="ingest a folder of documents (owners from front matter or .provenance.yaml)")
    ig.add_argument("folder")
    ig.add_argument("--db", default="data/provenance.db")
    ig.add_argument("--seed", type=int, default=7, help="start from the demo corpus when the database is empty")
    cc = sub.add_parser("codecheck", help="compare a repository's config, CODEOWNERS and deploy manifests to the docs")
    cc.add_argument("repo", nargs="?", help="repository path (default: generate the demo repository)")
    cc.add_argument("--seed", type=int, default=7)
    bv = sub.add_parser("benchmark-v2", help="export anonymised pilot labels (decisions, accepted feedback, failure cases)")
    bv.add_argument("--db", default="data/provenance.db")
    bv.add_argument("--out", default="benchmarks/v2.json")
    ed = sub.add_parser("eval-docs", help="score detection on a labelled folder of documents people wrote")
    ed.add_argument("folder", nargs="?", default="evaluation/handwritten-v1")
    ed.add_argument("--json", help="write the full report JSON here")
    ed.add_argument("--markdown", help="write a markdown report here")
    ed.add_argument("--extractor", choices=["rules", "llm", "hybrid"], default="rules",
                    help="claim extractor; llm and hybrid need PROVENANCE_LLM (see .env)")
    av = sub.add_parser("audit-verify", help="recompute the hash chains of the decision and audit logs")
    av.add_argument("--db", default="data/provenance.db")
    s = sub.add_parser("serve", help="run the API and web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--seed", type=int, default=7)
    m = sub.add_parser("mcp", help="run the MCP server (stdio) acting as a user")
    m.add_argument("--user", required=True)
    m.add_argument("--seed", type=int, default=7)
    w = sub.add_parser("warehouse", help="build the demo analytics warehouse (SQLite)")
    w.add_argument("--out", default="data/warehouse.db")
    args = p.parse_args(argv)

    if args.cmd == "warehouse":
        from .platform.sql_agent import build_demo_warehouse
        print(f"wrote {build_demo_warehouse(args.out)}")
        return 0
    if args.cmd == "mcp":
        import os
        from .benchmark.generator import generate
        from .benchmark.loader import build_engine
        from .platform.mcp_server import build_server
        from .platform.sql_agent import SQLAgent, build_demo_warehouse
        from .qa import Answerer
        engine, _ = build_engine(generate(args.seed), db_path=os.environ.get("PROVENANCE_DB", ":memory:"))
        wh = os.environ.get("PROVENANCE_WAREHOUSE") or str(build_demo_warehouse("data/warehouse.db"))
        build_server(engine, Answerer(engine), args.user, SQLAgent(wh)).run("stdio")
        return 0

    if args.cmd == "compare":
        from .benchmark.regression import compare, load_known_failures
        cur = json.loads(Path(args.current).read_text(encoding="utf-8"))
        base = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        cur = cur[0] if isinstance(cur, list) else cur
        base = base[0] if isinstance(base, list) else base
        r = compare(cur, base, load_known_failures(args.known_failures), max_drop=args.max_drop)
        print(json.dumps(r, indent=1))
        return 0 if r["ok"] else 1
    if args.cmd == "release":
        from .benchmark.regression import save_release
        res = json.loads(Path(args.results).read_text(encoding="utf-8"))
        res = res[0] if isinstance(res, list) else res
        print(f"wrote {save_release(res, args.out)}")
        return 0
    if args.cmd == "ingest":
        from .benchmark.generator import generate
        from .benchmark.loader import build_engine
        from .ingest.connectors import FolderConnector
        from .ingest.worker import IngestionWorker
        from .pipeline import Engine
        from .store import open_store
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        st = open_store(args.db)
        has = st.count("source") > 0
        st.db.close()
        engine = Engine.restore(args.db) if has else build_engine(generate(args.seed), db_path=args.db)[0]
        events, skipped = FolderConnector(args.folder).scan()
        done = IngestionWorker(engine).run_now(events)
        for t in done:
            r_ = t.get("report", {})
            print(f"{t['state']:6} {t['title'][:50]:50} claims={r_.get('claims', '-')} conflicts={r_.get('conflicts_created', '-')}"
                  + (f" error={t['error']}" if t.get("error") else ""))
        for sk in skipped:
            print(f"skip   {sk.get('path')}: {sk['reason']}")
        return 0 if all(t["state"] == "done" for t in done) else 1
    if args.cmd == "codecheck":
        from .benchmark.generator import generate
        if args.repo:
            from .benchmark.loader import build_engine
            from .codecheck import CodeConnector
            engine, _ = build_engine(generate(args.seed))
            admin = next(u for u in engine.users.values() if "admin" in u.roles)
            r = CodeConnector(engine).sync(args.repo, Path(args.repo).resolve().name, "Platform Architecture", [admin.id])
            print(json.dumps(r, indent=1))
            for cf in engine.conflicts.values():
                if cf.type != "code_vs_doc" or cf.state == "suppressed":
                    continue
                a, b = engine.claims[cf.claim_a], engine.claims[cf.claim_b]
                code, doc = (a, b) if a.source_id == r["source_id"] else (b, a)
                print(f"- {engine.entities[cf.entity_id].canonical_name}: code {code.extra.get('code_ref', '')} says "
                      f"\"{code.span.text}\"; docs ({engine.sources[doc.source_id].title}) say \"{doc.span.text}\"")
            return 0
        from .codecheck import evaluate_code_vs_doc
        print(json.dumps(evaluate_code_vs_doc(generate(args.seed)), indent=1))
        return 0
    if args.cmd == "benchmark-v2":
        from .benchmark.v2 import build, save
        from .pipeline import Engine
        engine = Engine.restore(args.db)
        print(f"wrote {save(build(engine), args.out)}")
        return 0
    if args.cmd == "generate":
        from .benchmark.generator import generate, save
        case = generate(args.seed, args.docs)
        path = save(case, Path(args.out) / f"{case['id']}.json")
        print(f"wrote {path} ({case['labels']})")
        return 0
    if args.cmd == "eval":
        from .benchmark.evaluate import evaluate
        from .benchmark.generator import generate
        from .benchmark.regression import compare, load_known_failures
        seeds = args.seed or [7, 1337]
        results, ok = [], True
        llm = None
        if args.llm_baseline:
            from .platform.llm import get_llm
            llm = get_llm("judge")
            if llm is None:
                print("--llm-baseline needs PROVENANCE_LLM configured; skipping the LLM baseline")
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8")) if args.baseline else None
        known = load_known_failures(args.known_failures)
        for seed in seeds:
            case = generate(seed)
            r = evaluate(case, ablations=not args.no_ablations, llm_baseline=llm, red_team=not args.no_red_team)
            if args.retrieval_models:
                from .benchmark.evaluate import retrieval_matrix
                from .benchmark.loader import build_engine
                eng, _ = build_engine(case)
                r["retrieval"] = retrieval_matrix(case, eng, args.qdrant_url)
            results.append(r)
            ok &= r["release_ok"]
            d = r["detection"]["overall"]
            split = "seed 7, tuning" if seed == 7 else "seed 1337, same templates" if seed == 1337 else "custom"
            print(f"[{r['benchmark']} {split}] precision {d['precision']:.3f} recall {d['recall']:.3f} f1 {d['f1']:.3f} "
                  f"hard-neg FPR {r['detection']['hard_negative_fpr']:.4f} ndcg@10 {r['ndcg_at_10']} "
                  f"blended {r['answer_safety']['blended_answers']} leaks {r['access_safety']['access_leaks']} "
                  f"judge/doc {r['cost']['judge_calls_per_doc']} -> {'PASS' if r['release_ok'] else 'FAIL'} ({r['seconds']}s)")
            for k, v in r["gates"].items():
                if not v["pass"]:
                    print(f"    gate failed: {k} = {v['value']} (target {v['target']})")
            if baseline is not None and seed == baseline.get("seed", 7):
                cmp_ = compare(r, baseline, known)
                r["regression"] = cmp_
                ok &= cmp_["ok"]
                for b in cmp_["blocking"]:
                    print(f"    regression: {b}")
        if args.json:
            Path(args.json).write_text(json.dumps(results, indent=1), encoding="utf-8")
        if args.markdown:
            Path(args.markdown).write_text("\n\n".join(report_markdown(r) for r in results), encoding="utf-8")
        return 0 if ok else 1
    if args.cmd == "eval-docs":
        from .benchmark.evaluate import _commit
        from .benchmark.external import evaluate_folder, report_markdown as ext_md
        extractor = None
        if args.extractor != "rules":
            from .extract import make_extractor
            extractor = make_extractor(args.extractor)
        r = evaluate_folder(args.folder, extractor=extractor)
        r["extractor"] = getattr(extractor, "name", "rules")
        r["commit"] = _commit()
        print(f"[{args.folder} @ {r['commit']}] precision {r['precision']:.3f} recall {r['recall']:.3f} f1 {r['f1']:.3f} "
              f"(tp {r['tp']} fp {r['fp']} fn {r['fn']}); labelled statements with a claim "
              f"{r['labelled_statements_with_a_claim']}; non-conflicts flagged {r['non_conflicts_flagged']}")
        if r.get("extraction_failures"):
            print(f"  WARNING: {len(r['extraction_failures'])} section(s) failed extraction; the run is incomplete "
                  f"(first error: {r['extraction_failures'][0]['error']})")
        if args.json:
            Path(args.json).write_text(json.dumps(r, indent=1, default=str), encoding="utf-8")
        if args.markdown:
            Path(args.markdown).write_text(f"Commit `{r['commit']}`.\n\n" + ext_md(r), encoding="utf-8")
        return 0
    if args.cmd == "audit-verify":
        from .store import open_store
        st = open_store(args.db)
        ok = True
        for t in ("decisions", "audit_log"):
            v = st.verify_chain(t)
            ok &= v["ok"]
            print(f"{t}: {'ok' if v['ok'] else 'BROKEN at seq ' + str(v['first_bad_seq'])} "
                  f"({v['checked']} chained rows, {v['legacy_unchained']} older unchained rows) head {v['head']}")
        return 0 if ok else 1
    if args.cmd == "serve":
        import os
        import uvicorn
        os.environ.setdefault("PROVENANCE_SEED", str(args.seed))
        print(f"Provenance on http://{args.host}:{args.port}  (restoring from PROVENANCE_DB, or loading benchmark corpus seed {args.seed})")
        uvicorn.run("provenance.api:app", host=args.host, port=args.port, log_level="warning")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
