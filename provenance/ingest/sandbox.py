"""Parse an untrusted upload in a separate process with a time and memory limit.

A crafted PDF or DOCX can make a parser spin or allocate without bound. Run in
the server process, that stalls or kills every request. Here the parser runs
in a child Python process: it is killed when it exceeds PROVENANCE_PARSE_TIMEOUT
seconds (default 30), and on Linux and macOS its address space is capped at
PROVENANCE_PARSE_MEMORY_MB (default 1024). Windows has no rlimit, so there only
the timeout applies.

Protocol: the parent writes the file name, a newline and the raw bytes to the
child's stdin; the child prints one JSON object, either a ParsedDoc or an error.

PROVENANCE_PARSE_SANDBOX=0 parses in-process (faster, for trusted batch jobs).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from .parsers import ParsedDoc, UnsupportedFormat, parse_bytes


class ParseTimeout(UnsupportedFormat):
    pass


def _limits() -> tuple[float, int]:
    return float(os.environ.get("PROVENANCE_PARSE_TIMEOUT", "30")), int(os.environ.get("PROVENANCE_PARSE_MEMORY_MB", "1024"))


def parse_isolated(data: bytes, filename: str) -> ParsedDoc:
    if os.environ.get("PROVENANCE_PARSE_SANDBOX", "1") == "0":
        return parse_bytes(data, filename)
    timeout, mem_mb = _limits()
    preexec = None
    if os.name == "posix":
        def preexec():  # runs in the child before exec
            import resource
            cap = mem_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
            resource.setrlimit(resource.RLIMIT_CPU, (int(timeout) + 1, int(timeout) + 1))
    name = filename.replace("\n", " ").replace("\r", " ")
    try:
        proc = subprocess.run([sys.executable, "-m", "provenance.ingest.sandbox"], input=name.encode() + b"\n" + data,
                              capture_output=True, timeout=timeout, preexec_fn=preexec)
    except subprocess.TimeoutExpired:
        raise ParseTimeout(f"parsing took longer than {timeout:g} seconds and was stopped")
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        if "MemoryError" in (err[-1] if err else ""):
            raise UnsupportedFormat(f"parsing needed more than {mem_mb} MB of memory and was stopped")
        raise UnsupportedFormat("the parser failed on this file" + (f": {err[-1][:200]}" if err else ""))
    out = json.loads(proc.stdout.decode("utf-8"))
    if "error" in out:
        raise UnsupportedFormat(out["error"])
    return ParsedDoc(out["title"], out["text"], out["format"], out.get("meta") or {})


def _child() -> None:
    raw = sys.stdin.buffer.read()
    name, _, data = raw.partition(b"\n")
    try:
        doc = parse_bytes(data, name.decode("utf-8", "replace"))
        out = {"title": doc.title, "text": doc.text, "format": doc.format, "meta": doc.meta}
    except UnsupportedFormat as e:
        out = {"error": str(e)}
    except Exception as e:  # a malformed file: report it as unparseable, not a server error
        out = {"error": f"could not parse the file ({type(e).__name__}: {str(e)[:200]})"}
    sys.stdout.write(json.dumps(out, default=str))


if __name__ == "__main__":
    _child()
