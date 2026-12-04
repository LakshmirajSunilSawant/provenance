"""Background ingestion with a freshness measurement.

PRD freshness target: a newly ingested document is compared against its
related claims within 30 minutes. The worker records, for every document,
the time from arrival (when a connector or the upload API received it) to
the end of comparison, exports it as a Prometheus histogram and reports the
p95 and the share within the target.

Retrieval indices are rebuilt once per drained batch, not once per document.
"""
from __future__ import annotations

import queue
import threading
import time
import uuid
from dataclasses import asdict

from ..platform import telemetry as tm
from .connectors import DocumentEvent, apply_event

FRESHNESS_TARGET_S = 30 * 60


class IngestionWorker:
    def __init__(self, engine, lock=None, on_batch=None, snapshots=None, max_batch: int = 50):
        self.engine = engine
        self.lock = lock or threading.RLock()
        self.on_batch = on_batch
        self.snapshots = snapshots
        self.max_batch = max_batch
        self.q: queue.Queue = queue.Queue()
        self.tickets: dict[str, dict] = {}
        self.freshness: list[float] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -------------------------------------------------------------- API
    def submit(self, ev: DocumentEvent) -> str:
        tid = "ing-" + uuid.uuid4().hex[:10]
        self.tickets[tid] = {"id": tid, "title": ev.title, "source_id": ev.source_id, "state": "queued",
                             "connector": ev.connector}
        self.q.put((tid, ev))
        tm.QUEUE.set(self.q.qsize())
        self.start()
        return tid

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="provenance-ingest", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def drain(self, timeout: float = 60.0) -> None:
        """Block until the queue is empty (tests and the CLI)."""
        t0 = time.time()
        while (self.q.unfinished_tasks or any(t["state"] == "running" for t in self.tickets.values())) and time.time() - t0 < timeout:
            time.sleep(0.02)

    def run_now(self, events: list[DocumentEvent]) -> list[dict]:
        """Synchronous path: ingest a batch in the caller's thread."""
        out = [self._one(None, ev) for ev in events]
        if self.on_batch:
            with self.lock:   # the index rebuild replaces state that readers use
                self.on_batch()
        return out

    def report(self) -> dict:
        xs = sorted(self.freshness)
        p95 = xs[min(len(xs) - 1, int(0.95 * len(xs)))] if xs else None
        return {"documents": len(xs), "p95_seconds": round(p95, 3) if p95 is not None else None,
                "within_target_share": round(sum(x <= FRESHNESS_TARGET_S for x in xs) / len(xs), 4) if xs else None,
                "target_seconds": FRESHNESS_TARGET_S, "queued": self.q.qsize()}

    # -------------------------------------------------------------- internals
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                first = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            batch = [first]
            while len(batch) < self.max_batch:
                try:
                    batch.append(self.q.get_nowait())
                except queue.Empty:
                    break
            for tid, ev in batch:
                self._one(tid, ev)
            if self.on_batch:
                try:
                    with self.lock:
                        self.on_batch()
                except Exception:   # a failed index rebuild must not kill the worker
                    pass
            for _ in batch:
                self.q.task_done()
            tm.QUEUE.set(self.q.qsize())

    def _one(self, tid: str | None, ev: DocumentEvent) -> dict:
        t = self.tickets.setdefault(tid or ("ing-" + uuid.uuid4().hex[:10]), {"title": ev.title, "source_id": ev.source_id})
        t["state"] = "running"
        try:
            with self.lock:
                rep = apply_event(self.engine, ev, self.snapshots)
            fresh = time.time() - ev.arrived
            self.freshness.append(fresh)
            tm.FRESHNESS.observe(fresh)
            t.update(state="done", report=asdict(rep), freshness_seconds=round(fresh, 3))
        except Exception as e:
            t.update(state="failed", error=f"{type(e).__name__}: {e}")
        return t
