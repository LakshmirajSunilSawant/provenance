"""Connectors: deliver document versions from folders, databases and the web.

Every connector produces `DocumentEvent`s. A document is registered as a
source only when it declares an owner (CF-07: unowned sources block
indexing); events without an owner are reported as skipped, never indexed.

Metadata, in order of precedence:
  1. YAML front matter in Markdown files;
  2. a sidecar file next to the document (`<name>.meta.yaml` or `.meta.json`);
  3. folder defaults in `.provenance.yaml` (closest folder wins).
Keys: title, type, owner_team, owner_ids, access_groups, sensitivity,
review_interval_days, effective_date, source_id.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from ..models import Source
from .parsers import ParsedDoc, UnsupportedFormat, parse_bytes

SUPPORTED = (".md", ".markdown", ".txt", ".html", ".htm", ".xml", ".docx", ".pdf", ".json")
META_KEYS = ("title", "type", "owner_team", "owner_ids", "access_groups", "sensitivity", "review_interval_days",
             "effective_date", "source_id")


@dataclass
class DocumentEvent:
    source_id: str
    title: str
    text: str
    meta: dict
    effective_date: str
    raw: bytes = b""
    filename: str = ""
    connector: str = ""
    arrived: float = field(default_factory=time.time)

    @property
    def owned(self) -> bool:
        return bool(self.meta.get("owner_team")) and bool(self.meta.get("owner_ids"))


def _sid(prefix: str, key: str) -> str:
    return f"{prefix}-" + hashlib.sha1(key.encode()).hexdigest()[:10]


def event_from_parsed(doc: ParsedDoc, meta: dict, raw: bytes, filename: str, connector: str, key: str) -> DocumentEvent:
    m = {**meta, **{k: v for k, v in doc.meta.items() if k in META_KEYS}}
    if isinstance(m.get("owner_ids"), str):
        m["owner_ids"] = [x.strip() for x in m["owner_ids"].split(",") if x.strip()]
    if isinstance(m.get("access_groups"), str):
        m["access_groups"] = [x.strip() for x in m["access_groups"].split(",") if x.strip()]
    eff = str(m.get("effective_date") or date.today().isoformat())[:10]
    return DocumentEvent(str(m.get("source_id") or _sid("src", key)), str(m.get("title") or doc.title), doc.text, m, eff,
                         raw, filename, connector)


def apply_event(engine, ev: DocumentEvent, snapshots=None):
    """Register (or refresh) the source and ingest the version. Returns the IngestReport."""
    from ..pipeline import OwnerRequired
    if not ev.owned:
        raise OwnerRequired(f"'{ev.title}' declares no owner; it cannot be indexed")
    m = ev.meta
    src = engine.sources.get(ev.source_id)
    if src is None:
        src = Source(ev.source_id, ev.title, str(m.get("type", "policy")), str(m["owner_team"]), list(m["owner_ids"]),
                     list(m.get("access_groups") or ["all-staff"]), str(m.get("sensitivity", "general")),
                     int(m.get("review_interval_days", 365)), ev.effective_date)
        engine.add_source(src)
    snap = snapshots.put(ev.raw or ev.text.encode(), Path(ev.filename).suffix) if snapshots is not None else ""
    return engine.ingest(ev.source_id, ev.text, ev.effective_date, snapshot=snap)


# ---------------------------------------------------------------------- folder
class FolderConnector:
    name = "folder"

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _folder_meta(self, path: Path) -> dict:
        chain = []
        d = path.parent
        while True:
            f = d / ".provenance.yaml"
            if f.exists():
                chain.append(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
            if d == self.root or d.parent == d:
                break
            d = d.parent
        meta = {}
        for m in reversed(chain):      # closest folder wins
            meta.update(m)
        return meta

    @staticmethod
    def _sidecar(path: Path) -> dict:
        for ext in (".meta.yaml", ".meta.yml", ".meta.json"):
            f = path.with_name(path.name + ext)
            if f.exists():
                t = f.read_text(encoding="utf-8")
                return json.loads(t) if ext.endswith("json") else (yaml.safe_load(t) or {})
        return {}

    def scan(self) -> tuple[list[DocumentEvent], list[dict]]:
        events, skipped = [], []
        for p in sorted(self.root.rglob("*")):
            if not p.is_file() or p.name.startswith(".") or ".meta." in p.name or p.suffix.lower() not in SUPPORTED:
                continue
            rel = p.relative_to(self.root).as_posix()
            try:
                raw = p.read_bytes()
                doc = parse_bytes(raw, p.name)
            except (UnsupportedFormat, OSError, UnicodeDecodeError) as e:
                skipped.append({"path": rel, "reason": str(e)})
                continue
            meta = {**self._folder_meta(p), **self._sidecar(p)}
            ev = event_from_parsed(doc, meta, raw, p.name, self.name, f"{self.root.resolve()}|{rel}")
            if not ev.owned:
                skipped.append({"path": rel, "reason": "no owner declared (CF-07)"})
                continue
            events.append(ev)
        return events, skipped


# ---------------------------------------------------------------------- SQL
@dataclass
class SQLMapping:
    """Render rows of an allowlisted view as sentences.

    template uses column names, e.g.
      "On the {tier} tier, the {product} list price is ${price} per seat-month."
    """
    view: str
    template: str
    title: str
    owner_team: str
    owner_ids: list[str]
    access_groups: list[str] = field(default_factory=lambda: ["all-staff"])
    sensitivity: str = "general"
    type: str = "pricing"


class SQLConnector:
    """Reads allowlisted views read-only and turns each view into one document."""
    name = "sql"

    def __init__(self, path: str, mappings: list[SQLMapping]):
        self.path = path
        self.mappings = mappings

    def scan(self) -> tuple[list[DocumentEvent], list[dict]]:
        events, skipped = [], []
        db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            for m in self.mappings:
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", m.view):
                    skipped.append({"view": m.view, "reason": "invalid view name"})
                    continue
                cur = db.execute(f"SELECT * FROM {m.view}")
                cols = [c[0] for c in cur.description]
                lines = [f"# {m.title}", "", f"## {m.view}", ""]
                for row in cur.fetchall():
                    try:
                        lines.append(m.template.format(**dict(zip(cols, row))))
                    except (KeyError, ValueError) as e:
                        skipped.append({"view": m.view, "reason": f"template error: {e}"})
                        break
                text = "\n".join(lines) + "\n"
                meta = {"title": m.title, "type": m.type, "owner_team": m.owner_team, "owner_ids": m.owner_ids,
                        "access_groups": m.access_groups, "sensitivity": m.sensitivity}
                events.append(DocumentEvent(_sid("sql", f"{self.path}|{m.view}"), m.title, text, meta,
                                            date.today().isoformat(), text.encode(), f"{m.view}.sql.md", self.name))
        finally:
            db.close()
        return events, skipped


# ---------------------------------------------------------------------- web
class WebConnector:
    """Ingests allowlisted public pages found through the web agent (Tavily), screened for injection."""
    name = "web"

    def __init__(self, web_agent, owner_team: str, owner_ids: list[str]):
        self.web = web_agent
        self.owner_team, self.owner_ids = owner_team, owner_ids

    def scan(self, queries: list[str]) -> tuple[list[DocumentEvent], list[dict]]:
        events, skipped = [], []
        for q in queries:
            r = self.web.search(q)
            skipped += [{"url": d["url"], "reason": d["reason"]} for d in r.dropped]
            if r.error:
                skipped.append({"query": q, "reason": r.error})
            for x in r.results:
                text = f"# {x['title']}\n\n{x['content']}\n\nSource: {x['url']}\n"
                meta = {"title": x["title"], "type": "web", "owner_team": self.owner_team, "owner_ids": self.owner_ids,
                        "access_groups": ["all-staff"], "sensitivity": "general"}
                events.append(DocumentEvent(_sid("web", x["url"]), x["title"], text, meta, date.today().isoformat(),
                                            text.encode(), "page.md", self.name))
        return events, skipped
