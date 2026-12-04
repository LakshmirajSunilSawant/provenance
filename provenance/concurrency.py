"""Readers-writer lock for the shared engine.

The engine keeps its working state in Python dictionaries. Requests that only
read it (listing conflicts, answering a question) may run together; anything
that changes it (ingesting, deciding, editing rules) must run alone. Before
this lock existed, read endpoints ran with no lock at all while the ingest
thread mutated the same dictionaries, which can fail with "dictionary changed
size during iteration" or return an answer built from half-applied state.

Semantics:
* `with lock:` or `with lock.write():` takes the exclusive lock. It is
  re-entrant for the thread that holds it, so existing nested `with lock:`
  blocks keep working.
* `with lock.read():` takes a shared lock. Read locks are counted, not owned
  by a thread, so one may be released from a different thread than the one
  that took it (Starlette iterates streaming generators in a thread pool).
* The thread holding the write lock may also take a read lock.
* Waiting writers block new readers, so a steady stream of questions cannot
  starve ingestion.
* Upgrading (taking the write lock while holding a read lock) deadlocks, as
  with every readers-writer lock; endpoints are classified so it never happens.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager


class RWLock:
    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._writer: int | None = None
        self._depth = 0
        self._waiting_writers = 0

    # -- exclusive ---------------------------------------------------------
    def acquire(self) -> None:
        me = threading.get_ident()
        with self._cond:
            if self._writer == me:
                self._depth += 1
                return
            self._waiting_writers += 1
            try:
                while self._writer is not None or self._readers:
                    self._cond.wait()
            finally:
                self._waiting_writers -= 1
            self._writer, self._depth = me, 1

    def release(self) -> None:
        with self._cond:
            if self._writer != threading.get_ident():
                raise RuntimeError("write lock released by a thread that does not hold it")
            self._depth -= 1
            if not self._depth:
                self._writer = None
                self._cond.notify_all()

    def __enter__(self) -> "RWLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    @contextmanager
    def write(self):
        self.acquire()
        try:
            yield self
        finally:
            self.release()

    # -- shared ------------------------------------------------------------
    def acquire_read(self) -> bool:
        """Returns False when the caller already holds the write lock (nothing to release)."""
        me = threading.get_ident()
        with self._cond:
            if self._writer == me:
                return False
            while self._writer is not None or self._waiting_writers:
                self._cond.wait()
            self._readers += 1
            return True

    def release_read(self) -> None:
        with self._cond:
            self._readers -= 1
            if not self._readers:
                self._cond.notify_all()

    @contextmanager
    def read(self):
        counted = self.acquire_read()
        try:
            yield self
        finally:
            if counted:
                self.release_read()
