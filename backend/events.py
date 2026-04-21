"""
Event bus. Fans out events to any number of subscribers — the WebSocket
handlers subscribe here to stream live updates to the UI.

Also acts as the append-only event log for the deal (replacing what
would be Postgres in production).
"""

from __future__ import annotations
import asyncio
import time
import uuid
from collections import deque
from typing import Any
from dataclasses import dataclass, field, asdict


@dataclass
class Event:
    id: str
    ts: float
    deal_id: str
    kind: str
    payload: dict

    def to_dict(self) -> dict:
        return asdict(self)


class EventBus:
    def __init__(self, ring_size: int = 2000):
        self._subscribers: list[asyncio.Queue] = []
        self._log: deque[Event] = deque(maxlen=ring_size)
        self._lock = asyncio.Lock()

    async def emit(self, deal_id: str, kind: str, payload: dict = None):
        ev = Event(
            id=uuid.uuid4().hex[:12],
            ts=time.time(),
            deal_id=deal_id,
            kind=kind,
            payload=payload or {},
        )
        async with self._lock:
            self._log.append(ev)
            for q in list(self._subscribers):
                try:
                    q.put_nowait(ev.to_dict())
                except asyncio.QueueFull:
                    pass
        return ev

    async def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        async with self._lock:
            # Replay recent history so late subscribers get context
            for ev in list(self._log):
                try:
                    q.put_nowait(ev.to_dict())
                except asyncio.QueueFull:
                    break
            self._subscribers.append(q)
        return q

    async def unsubscribe(self, q: asyncio.Queue):
        async with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def snapshot(self) -> list[dict]:
        return [ev.to_dict() for ev in list(self._log)]

    def clear(self):
        self._log.clear()


BUS = EventBus()
