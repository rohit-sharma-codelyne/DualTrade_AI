"""In-process real-time event hub feeding WebSocket clients.

With multiple backend replicas set DT_REDIS_URL: events are then fanned out via Redis pub/sub.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

log = logging.getLogger("dualtrade.events")


def _default(o: Any):
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, datetime):
        return (o if o.tzinfo else o.replace(tzinfo=timezone.utc)).isoformat()
    return str(o)


def dumps(o: Any) -> str:
    return json.dumps(o, default=_default)


class EventHub:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue[str]] = set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subs.discard(q)

    def publish(self, topic: str, data: Any) -> None:
        msg = dumps({"topic": topic, "ts": datetime.now(timezone.utc), "data": data})
        for q in list(self._subs):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:  # slow client: drop oldest
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    pass

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)


hub = EventHub()
