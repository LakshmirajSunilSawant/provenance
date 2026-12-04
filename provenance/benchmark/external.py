"""Evaluate on a labelled folder of real (or realistic) documents.

The generated benchmark measures the pipeline on documents written from the
same phrase templates the rule-based extractor was built around, so its
scores say little about documents written by people. This evaluator takes a
folder that nobody generated:

    <folder>/docs/*.md|.html|.docx|.pdf|...   documents; owners from front matter,
                                               a sidecar or docs/.provenance.yaml
    <folder>/labels.yaml                       users, conflicts, non-conflicts

labels.yaml:

    as_of: 2026-12-01                # the evaluation date (decay, temporal rules)
    users: [{id, name, groups, roles, team}]
    conflicts:                       # pairs a reader would want flagged
      - id: c1
        type: value                  # value | temporal | reference | scope_overlap (reported, not scored)
        a: {doc: travel-policy, quote: "exact words from the document"}
        b: {doc: handbook, quote: "..."}
    non_conflicts:                   # look alike but are fine (different scope, superseded, paraphrase)
      - id: n1
        why: different regions
        a: {...}
        b: {...}

A detected conflict matches a label when its two claims come from the
labelled documents and each claim's span overlaps the labelled quote. Each
label matches at most one detection. Every detection that matches no
conflict label is a false positive, whether or not a non-conflict label
names it; non-conflict labels only make the report say why.

The report lists every miss and every false positive with the text involved:
on documents people wrote, the failures are the useful part.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml


@dataclass
class _Quote:
    doc: str
    quote: str


def _load(folder: Path) -> dict:
    spec = yaml.safe_load((folder / "labels.yaml").read_text(encoding="utf-8")) or {}
    for key in ("conflicts", "non_conflicts"):
        spec.setdefault(key, [])
    return spec


def _range(content: str, quote: str) -> tuple[int, int] | None:
    i = content.find(quote)
    if i >= 0:
        return i, i + len(quote)
    # tolerate differences in whitespace only
    pat = r"\s+".join(re.escape(w) for w in quote.split())
    m = re.search(pat, content)
    return (m.start(), m.end()) if m else None


def evaluate_folder(folder: str | Path, extractor=None) -> dict:
    from ..ingest.connectors import FolderConnector
    from ..ingest.worker import IngestionWorker
    from ..models import ConflictState, User
    from ..pipeline import Engine

    folder = Path(folder)
    spec = _load(folder)
    today = spec.get("as_of")
    today = date.fromisoformat(str(today)) if today else None
    eng = Engine(today=today, extractor=extractor)
    for u in spec.get("users", []):
        eng.add_user(User(u["id"], u.get("name", u["id"]), list(u.get("groups", ["all-staff"])),
                          list(u.get("roles", ["owner"])), u.get("team", "")))

    events, skipped = FolderConnector(folder / "docs").scan()
    for ev in events:   # documents are named by file stem in labels.yaml
        ev.source_id = str(ev.meta.get("source_id") or Path(ev.filename).stem)
    events.sort(key=lambda ev: ev.effective_date)
    done = IngestionWorker(eng).run_now(events)
    failed = [{"doc": t.get("source_id"), "error": t.get("error")} for t in done if t.get("state") != "done"]

    # labelled quote -> (source_id, char range in that source's latest version)
    latest = {}
    for v in eng.versions.values():
        if v.source_id not in latest or v.version > latest[v.source_id].version:
            latest[v.source_id] = v

    def locate(q: dict, label_id: str) -> tuple[str, tuple[int, int]]:
        doc = q["doc"]
        if doc not in latest:
            raise ValueError(f"label {label_id}: no document '{doc}' was ingested")
        r = _range(latest[doc].content, q["quote"])
        if r is None:
            raise ValueError(f"label {label_id}: quote not found in {doc}: {q['quote']!r}")
        return doc, r

    def span_of(cid: str) -> tuple[str, int, int, str]:
        c = eng.claims[cid]
        return c.source_id, c.span.start, c.span.end, c.span.text

    def overlaps(span, loc) -> bool:
        (sid, s, e, _), (doc, (a, b)) = span, loc
        return sid == doc and s < b and a < e

    labels = [(lab, locate(lab["a"], lab["id"]), locate(lab["b"], lab["id"])) for lab in spec["conflicts"]]
    negatives = [(lab, locate(lab["a"], lab["id"]), locate(lab["b"], lab["id"])) for lab in spec["non_conflicts"]]

    flagged = [cf for cf in eng.conflicts.values() if cf.state != ConflictState.SUPPRESSED.value]
    suppressed = [cf for cf in eng.conflicts.values() if cf.state == ConflictState.SUPPRESSED.value]

    def matches(cf, la, lb) -> bool:
        a, b = span_of(cf.claim_a), span_of(cf.claim_b)
        return (overlaps(a, la) and overlaps(b, lb)) or (overlaps(a, lb) and overlaps(b, la))

    used: set[str] = set()
    hits, misses = [], []
    for lab, la, lb in labels:
        cf = next((c for c in flagged if c.id not in used and matches(c, la, lb)), None)
        if cf:
            used.add(cf.id)
            hits.append({"label": lab["id"], "type": lab.get("type", ""), "conflict": cf.id, "detected_type": cf.type})
        else:
            sup = next((c for c in suppressed if matches(c, la, lb)), None)
            misses.append({"label": lab["id"], "type": lab.get("type", ""), "a": lab["a"], "b": lab["b"],
                           "extracted_a": _claims_at(eng, *la), "extracted_b": _claims_at(eng, *lb),
                           "note": f"detected but suppressed ({sup.suppressed_by})" if sup else ""})
    false_pos = []
    for cf in flagged:
        if cf.id in used:
            continue
        neg = next((lab["id"] + ": " + lab.get("why", "") for lab, la, lb in negatives if matches(cf, la, lb)), "")
        a, b = span_of(cf.claim_a), span_of(cf.claim_b)
        false_pos.append({"conflict": cf.id, "type": cf.type, "a": {"doc": a[0], "span": a[3]}, "b": {"doc": b[0], "span": b[3]},
                          "labelled_non_conflict": neg})

    tp, fp, fn = len(hits), len(false_pos), len(misses)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    by_type: dict[str, dict] = {}
    for lab, _, _ in labels:
        t = lab.get("type", "")
        by_type.setdefault(t, {"labelled": 0, "found": 0})["labelled"] += 1
    for h in hits:
        by_type[h["type"]]["found"] += 1
    quotes = [x for lab, la, lb in labels for x in (la, lb)]
    covered = sum(1 for doc, rng in quotes if _claims_at(eng, doc, rng))
    neg_flagged = sum(1 for f in false_pos if f["labelled_non_conflict"])
    return {
        "folder": folder.as_posix(), "documents": len(events) - len(failed), "failed_documents": failed, "skipped": skipped,
        "claims": sum(1 for c in eng.claims.values() if c.active), "flagged": len(flagged), "suppressed": len(suppressed),
        "labels": {"conflicts": len(labels), "non_conflicts": len(negatives)},
        "precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
        "tp": tp, "fp": fp, "fn": fn,
        "labelled_statements_with_a_claim": f"{covered}/{len(quotes)}",
        "non_conflicts_flagged": f"{neg_flagged}/{len(negatives)}",
        "recall_by_type": {t: f"{v['found']}/{v['labelled']}" for t, v in sorted(by_type.items())},
        "hits": hits, "misses": misses, "false_positives": false_pos,
        "extraction_failures": [{"doc": f.get("source_id"), "section": f.get("section", ""), "error": str(f.get("error", ""))[:200]}
                                for f in eng.extraction_failures],
    }


def _claims_at(eng, doc: str, rng: tuple[int, int]) -> list[str]:
    a, b = rng
    return [f"{c.subject} = {c.value.get('raw', '')}" for c in eng.claims.values()
            if c.active and c.source_id == doc and c.span.start < b and a < c.span.end]


def report_markdown(r: dict) -> str:
    lines = [f"## External evaluation: `{r['folder']}`", "",
             f"{r['documents']} documents, {r['claims']} claims extracted, {r['flagged']} conflicts flagged "
             f"({r['suppressed']} more suppressed). Labels: {r['labels']['conflicts']} conflicts, "
             f"{r['labels']['non_conflicts']} look-alike non-conflicts.", "",
             "| Precision | Recall | F1 | TP | FP | FN | Labelled statements with a claim | Non-conflicts flagged |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |",
             f"| {r['precision']:.3f} | {r['recall']:.3f} | {r['f1']:.3f} | {r['tp']} | {r['fp']} | {r['fn']} | "
             f"{r['labelled_statements_with_a_claim']} | {r['non_conflicts_flagged']} |", "",
             "Recall by labelled type: " + ", ".join(f"{k} {v}" for k, v in r["recall_by_type"].items()) + ".", ""]
    fails = r.get("extraction_failures") or []
    if fails:
        lines += [f"**{len(fails)} section(s) failed extraction, so this run is incomplete.** "
                  "A provider error (such as a rate limit) drops the section, not the run. First errors:", ""]
        lines += [f"- {f['doc']} / {f['section']}: {f['error']}" for f in fails[:5]] + [""]
    if r["misses"]:
        lines += ["### Missed conflicts", ""]
        for m in r["misses"]:
            why = m["note"] or ("no claim extracted from " + " or ".join(
                s for s, ex in (("side A", m["extracted_a"]), ("side B", m["extracted_b"])) if not ex)
                if not (m["extracted_a"] and m["extracted_b"]) else "both sides extracted, not paired or judged consistent")
            lines.append(f"- **{m['label']}** ({m['type']}): \"{m['a']['quote']}\" ({m['a']['doc']}) vs "
                         f"\"{m['b']['quote']}\" ({m['b']['doc']}). {why}.")
        lines.append("")
    if r["false_positives"]:
        lines += ["### False positives", ""]
        for f in r["false_positives"]:
            tag = f" Labelled non-conflict {f['labelled_non_conflict']}." if f["labelled_non_conflict"] else ""
            lines.append(f"- {f['type']}: \"{f['a']['span']}\" ({f['a']['doc']}) vs \"{f['b']['span']}\" ({f['b']['doc']}).{tag}")
        lines.append("")
    if r["failed_documents"]:
        lines += ["### Documents that failed to ingest", ""] + [f"- {d['doc']}: {d['error']}" for d in r["failed_documents"]] + [""]
    return "\n".join(lines)
