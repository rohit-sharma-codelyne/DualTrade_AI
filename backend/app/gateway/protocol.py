"""Signed RPC protocol between the backend and Windows MT5 workers.

Each request carries headers:
  X-DT-Timestamp: unix seconds
  X-DT-Nonce:     random hex (single use)
  X-DT-Signature: hex(HMAC-SHA256(secret, f"{ts}.{nonce}.{body}"))

Transport must be HTTPS (or a private WireGuard/IPsec tunnel). This file is copied verbatim
into the worker package so both sides use the identical algorithm.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time


def sign(secret: str, ts: str, nonce: str, body: bytes) -> str:
    msg = ts.encode() + b"." + nonce.encode() + b"." + body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def make_headers(secret: str, body: bytes) -> dict[str, str]:
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    return {"X-DT-Timestamp": ts, "X-DT-Nonce": nonce, "X-DT-Signature": sign(secret, ts, nonce, body),
            "Content-Type": "application/json"}


class NonceCache:
    def __init__(self, ttl: int = 120):
        self.ttl = ttl
        self._seen: dict[str, float] = {}

    def check_and_add(self, nonce: str) -> bool:
        now = time.time()
        if len(self._seen) > 10000:
            self._seen = {k: v for k, v in self._seen.items() if now - v < self.ttl}
        if nonce in self._seen:
            return False
        self._seen[nonce] = now
        return True


def verify(secret: str, headers: dict[str, str], body: bytes, nonces: NonceCache, tolerance: int = 30) -> bool:
    ts = headers.get("x-dt-timestamp", "")
    nonce = headers.get("x-dt-nonce", "")
    sig = headers.get("x-dt-signature", "")
    if not (ts.isdigit() and nonce and sig):
        return False
    if abs(time.time() - int(ts)) > tolerance:
        return False
    if not hmac.compare_digest(sign(secret, ts, nonce, body), sig):
        return False
    return nonces.check_and_add(nonce)
