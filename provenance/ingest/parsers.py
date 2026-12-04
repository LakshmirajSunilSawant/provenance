"""Parsers: turn source files into the markdown text the pipeline extracts from.

Supported inputs (EKIP multi-source ingestion):
  * Markdown and plain text, with optional YAML front matter for metadata;
  * HTML wiki exports (Confluence, generic HTML): headings become `#` lines,
    list items become `- ` lines, tables become one sentence per row;
  * MediaWiki XML exports: `== Heading ==` becomes `## Heading`;
  * DOCX (Office Open XML), read with the standard library: Heading styles
    become `#` lines;
  * PDF, through pypdf (optional dependency): text per page; lines that look
    like numbered headings ("4.2 Meals") become `##` lines;
  * JSON incident reports ({title, summary, impact, root_cause, timeline,
    actions}) and other JSON objects (key: value lines).

Parsing never invents text: the output is a re-layout of the source words, so
claim spans point at words the source actually contains.

Untrusted input: XML with a DOCTYPE (entity expansion) is refused, DOCX archives
are checked for their unpacked size before anything is read (zip bombs), PDFs
are capped by page count, and output is capped in length. The API also runs
parsing in a separate process with a time and memory limit (sandbox.py).
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

import yaml


@dataclass
class ParsedDoc:
    title: str
    text: str
    format: str
    meta: dict = field(default_factory=dict)


class UnsupportedFormat(ValueError):
    pass


MAX_UNPACKED_BYTES = 100_000_000     # DOCX: total size of all archive members once unpacked
MAX_COMPRESSION_RATIO = 200          # DOCX: a member that expands more than this is treated as a bomb
MAX_PDF_PAGES = 1000
MAX_TEXT_CHARS = 5_000_000


def _xml(data: bytes | str):
    """Parse XML from an untrusted file. DOCTYPE declarations are refused: none of the supported
    formats need them, and they are how entity-expansion attacks ("billion laughs") start."""
    blob = (data if isinstance(data, bytes) else data.encode("utf-8", "ignore")).upper()
    if b"<!DOCTYPE" in blob or b"<!ENTITY" in blob:
        raise UnsupportedFormat("XML with a DOCTYPE or entity declarations is not accepted")
    return ET.fromstring(data)


def _cap(doc: "ParsedDoc") -> "ParsedDoc":
    if len(doc.text) > MAX_TEXT_CHARS:
        raise UnsupportedFormat(f"document text is longer than {MAX_TEXT_CHARS:,} characters")
    return doc


def parse_bytes(data: bytes, filename: str) -> ParsedDoc:
    return _cap(_parse(data, filename))


def _parse(data: bytes, filename: str) -> ParsedDoc:
    name = filename.lower()
    stem = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or "Untitled"
    if name.endswith((".md", ".markdown", ".txt")):
        return _markdown(data.decode("utf-8", errors="replace"), stem)
    if name.endswith((".html", ".htm")):
        return _html(data.decode("utf-8", errors="replace"), stem)
    if name.endswith(".xml"):
        return _mediawiki(data.decode("utf-8", errors="replace"), stem)
    if name.endswith(".docx"):
        return _docx(data, stem)
    if name.endswith(".pdf"):
        return _pdf(data, stem)
    if name.endswith(".json"):
        return _json(data.decode("utf-8", errors="replace"), stem)
    raise UnsupportedFormat(f"unsupported file type: {filename}")


def parse_file(path: str | Path) -> ParsedDoc:
    p = Path(path)
    return parse_bytes(p.read_bytes(), p.name)


# ---------------------------------------------------------------------- markdown
def _markdown(text: str, stem: str) -> ParsedDoc:
    meta = {}
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if m:
        try:
            meta = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            meta = {}
        text = text[m.end():]
    h = re.search(r"^#\s+(.+)$", text, re.M)
    title = str(meta.get("title") or (h.group(1).strip() if h else stem))
    return ParsedDoc(title, text.strip() + "\n", "markdown", meta if isinstance(meta, dict) else {})


# ---------------------------------------------------------------------- html
class _HTMLToMarkdown(HTMLParser):
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "br", "section", "article", "td", "th"}

    def __init__(self):
        super().__init__()
        self.out: list[str] = []
        self.buf: list[str] = []
        self.prefix = ""
        self.skip = 0
        self.title = ""
        self.in_title = False
        self.row: list[str] = []
        self.in_cell = False

    def flush(self):
        t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if t:
            self.out.append(self.prefix + t)
        self.buf, self.prefix = [], ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer"):
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in ("td", "th"):
            self.in_cell = True
            self.buf = []
        elif tag in self.BLOCK:
            self.flush()
            if re.fullmatch(r"h[1-6]", tag):
                self.prefix = "#" * min(3, int(tag[1])) + " "
            elif tag == "li":
                self.prefix = "- "

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer"):
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in ("td", "th"):
            self.row.append(re.sub(r"\s+", " ", "".join(self.buf)).strip())
            self.buf, self.in_cell = [], False
        elif tag == "tr":
            cells = [c for c in self.row if c]
            if cells:
                self.out.append("; ".join(cells) + ".")
            self.row = []
        elif tag in self.BLOCK:
            self.flush()

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title += data
            return
        self.buf.append(data)


def _html(text: str, stem: str) -> ParsedDoc:
    p = _HTMLToMarkdown()
    p.feed(text)
    p.flush()
    lines = p.out
    title = p.title.strip() or next((ln[2:] for ln in lines if ln.startswith("# ")), stem)
    if not any(ln.startswith("# ") for ln in lines):
        lines = [f"# {title}"] + lines
    return ParsedDoc(title, "\n\n".join(lines) + "\n", "html")


# ---------------------------------------------------------------------- mediawiki
def _mediawiki(text: str, stem: str) -> ParsedDoc:
    try:
        root = _xml(text)
    except ET.ParseError as e:
        raise UnsupportedFormat(f"not a MediaWiki export: {e}")
    ns = re.match(r"\{.*\}", root.tag)
    ns = ns.group(0) if ns else ""
    page = root.find(f".//{ns}page")
    if page is None:
        raise UnsupportedFormat("MediaWiki export has no page")
    title = (page.findtext(f"{ns}title") or stem).strip()
    wiki = page.findtext(f".//{ns}text") or ""
    out = [f"# {title}"]
    for line in wiki.splitlines():
        m = re.match(r"^(=+)\s*(.*?)\s*\1\s*$", line)
        if m:
            out.append("#" * min(3, len(m.group(1))) + " " + m.group(2))
            continue
        line = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", line)   # [[link|text]] -> text
        line = re.sub(r"'''?", "", line)
        line = re.sub(r"^\*+\s*", "- ", line)
        out.append(line)
    return ParsedDoc(title, "\n".join(out).strip() + "\n", "mediawiki")


# ---------------------------------------------------------------------- docx
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx(data: bytes, stem: str) -> ParsedDoc:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except zipfile.BadZipFile as e:
        raise UnsupportedFormat(f"not a DOCX file: {e}")
    if sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
        raise UnsupportedFormat("DOCX unpacks to more than 100 MB")
    for i in infos:
        if i.compress_size and i.file_size / i.compress_size > MAX_COMPRESSION_RATIO and i.file_size > 1_000_000:
            raise UnsupportedFormat(f"DOCX member {i.filename} is compressed suspiciously well (possible zip bomb)")
    try:
        xml = z.read("word/document.xml")
    except KeyError as e:
        raise UnsupportedFormat(f"not a DOCX file: {e}")
    root = _xml(xml)
    lines, title = [], ""
    for p in root.iter(f"{_W}p"):
        style = p.find(f"{_W}pPr/{_W}pStyle")
        sval = style.get(f"{_W}val", "") if style is not None else ""
        text = "".join(t.text or "" for t in p.iter(f"{_W}t")).strip()
        if not text:
            continue
        m = re.match(r"(?i)heading\s*(\d)|title", sval)
        if m:
            level = 1 if sval.lower() == "title" else min(3, int(m.group(1)))
            lines.append("#" * level + " " + text)
            title = title or text
        elif p.find(f"{_W}pPr/{_W}numPr") is not None:
            lines.append("- " + text)
        else:
            lines.append(text)
    try:
        core = _xml(z.read("docProps/core.xml"))
        dc_title = next((e.text for e in core if e.tag.endswith("}title") and e.text), "")
    except KeyError:
        dc_title = ""
    title = dc_title or title or stem
    if not lines or not lines[0].startswith("# "):
        lines.insert(0, f"# {title}")
    return ParsedDoc(title, "\n\n".join(lines) + "\n", "docx")


# ---------------------------------------------------------------------- pdf
def _pdf(data: bytes, stem: str) -> ParsedDoc:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise UnsupportedFormat("PDF support needs pypdf (pip install pypdf)") from e
    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > MAX_PDF_PAGES:
        raise UnsupportedFormat(f"PDF has more than {MAX_PDF_PAGES} pages")
    title = (reader.metadata.title if reader.metadata and reader.metadata.title else "") or stem
    lines = [f"# {title}"]
    for page in reader.pages:
        for raw in (page.extract_text() or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if re.match(r"^\d+(?:\.\d+)*\s+[A-Z][A-Za-z ,&/-]{2,60}$", line) and not line.endswith("."):
                lines.append("## " + line)
            else:
                lines.append(line)
    # join wrapped lines inside paragraphs: a line that does not end a sentence continues on the next
    out: list[str] = []
    for ln in lines:
        if out and not out[-1].startswith("#") and not ln.startswith("#") and not re.search(r"[.!?:]$", out[-1]):
            out[-1] += " " + ln
        else:
            out.append(ln)
    return ParsedDoc(title, "\n".join(out) + "\n", "pdf")


# ---------------------------------------------------------------------- json
def _json(text: str, stem: str) -> ParsedDoc:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        raise UnsupportedFormat(f"invalid JSON: {e}")
    if not isinstance(obj, dict):
        raise UnsupportedFormat("JSON documents must be objects")
    title = str(obj.get("title") or obj.get("name") or stem)
    if {"summary", "timeline"} & set(obj) or obj.get("type") == "incident":
        lines = [f"# {title}"]
        for key, head in (("summary", "Summary"), ("impact", "Impact"), ("root_cause", "Root cause")):
            if obj.get(key):
                lines += [f"## {head}", str(obj[key])]
        if obj.get("timeline"):
            lines.append("## Timeline")
            for ev in obj["timeline"]:
                lines.append("- " + (f"{ev.get('at', '')}: {ev.get('event', '')}" if isinstance(ev, dict) else str(ev)))
        if obj.get("actions"):
            lines.append("## Actions")
            lines += [f"- {a}" for a in obj["actions"]]
        meta = {k: obj[k] for k in ("owner_team", "owner_ids", "effective_date", "severity") if k in obj}
        return ParsedDoc(title, "\n".join(lines) + "\n", "incident", meta)
    lines = [f"# {title}"] + [f"- {k}: {v}" for k, v in obj.items() if isinstance(v, (str, int, float)) and k != "title"]
    return ParsedDoc(title, "\n".join(lines) + "\n", "json")
