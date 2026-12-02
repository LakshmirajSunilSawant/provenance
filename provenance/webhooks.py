"""Conflict webhooks (CF-17): signed, retried with exponential backoff and jitter."""
from __future__ import annotations

import hashlib
import hmac
import json
import random
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

SIGNATURE_HEADER = "X-Provenance-Signature"
TIMESTAMP_HEADER = "X-Provenance-Timestamp"


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def verify(secret: str, timestamp: str, body: bytes, signature: str, tolerance_s: int = 300, now: float | None = None) -> bool:
    if abs((now or time.time()) - float(timestamp)) > tolerance_s:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


@dataclass
class Subscription:
    id: str
    url: str
    secret: str
    events: list[str] = field(default_factory=lambda: ["conflict.created", "conflict.updated", "conflict.resolved"])


@dataclass
class Delivery:
    subscription_id: str
    event_seq: int
    attempts: int
    status: int | None
    ok: bool
    error: str = ""


class Dispatcher:
    def __init__(self, store, client: httpx.Client | None = None, max_attempts: int = 5, base_delay: float = 0.5,
                 sleep: Callable[[float], None] = time.sleep):
        self.store = store
        self.client = client or httpx.Client(timeout=5.0)
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.sleep = sleep
        self.subscriptions: dict[str, Subscription] = {}
        self.cursor = 0
        self.log: list[Delivery] = []

    def subscribe(self, sub: Subscription) -> None:
        self.subscriptions[sub.id] = sub

    def pump(self) -> list[Delivery]:
        """Deliver all events after the cursor (at-least-once)."""
        out = []
        for ev in self.store.events(after=self.cursor):
            for sub in self.subscriptions.values():
                if ev["type"] in sub.events:
                    out.append(self._deliver(sub, ev))
            self.cursor = ev["seq"]
        self.log += out
        return out

    def _deliver(self, sub: Subscription, ev: dict) -> Delivery:
        body = json.dumps({"id": ev["seq"], "type": ev["type"], "created_at": ev["created_at"], "data": ev["data"]}).encode()
        err, status = "", None
        for attempt in range(1, self.max_attempts + 1):
            ts = str(int(time.time()))
            headers = {"Content-Type": "application/json", SIGNATURE_HEADER: sign(sub.secret, ts, body), TIMESTAMP_HEADER: ts}
            try:
                r = self.client.post(sub.url, content=body, headers=headers)
                status = r.status_code
                if 200 <= r.status_code < 300:
                    return Delivery(sub.id, ev["seq"], attempt, status, True)
                if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
                    return Delivery(sub.id, ev["seq"], attempt, status, False, "client error; not retried")
                err = f"HTTP {r.status_code}"
            except httpx.HTTPError as e:
                err = type(e).__name__
            if attempt < self.max_attempts:
                delay = self.base_delay * (2 ** (attempt - 1))
                self.sleep(delay + random.uniform(0, delay / 2))
        return Delivery(sub.id, ev["seq"], self.max_attempts, status, False, err)
