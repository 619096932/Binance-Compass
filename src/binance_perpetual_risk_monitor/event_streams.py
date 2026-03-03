from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from .storage import RiskJsonStore
from .timeutils import ensure_ts


class JsonlEventStream:
    def __init__(self, path: Path, store: RiskJsonStore) -> None:
        self.path = path
        self.store = store
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    async def emit(self, payload: dict[str, Any]) -> dict[str, Any]:
        event = dict(payload)
        event.setdefault("ts", ensure_ts())
        await self.store.append_jsonl(self.path, [event])
        self._publish(event)
        return event

    async def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self.store.read_recent_jsonl(self.path, limit=limit)

    async def stream(self, limit: int = 100):
        if limit > 0:
            for event in await self.recent(limit=limit):
                yield self._encode(event)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(queue)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield self._encode(event)
        finally:
            self._subscribers.discard(queue)

    def _publish(self, payload: dict[str, Any]) -> None:
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for subscriber in self._subscribers:
            try:
                subscriber.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    subscriber.get_nowait()
                    subscriber.put_nowait(payload)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    stale.append(subscriber)
        for subscriber in stale:
            self._subscribers.discard(subscriber)

    @staticmethod
    def _encode(payload: dict[str, Any]) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"


class LiveEventStream:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._latest: dict[str, Any] | None = None

    async def emit(self, payload: dict[str, Any]) -> dict[str, Any]:
        event = dict(payload)
        event.setdefault("ts", ensure_ts())
        self._latest = event
        self._publish(event)
        return event

    async def recent(self, limit: int = 1) -> list[dict[str, Any]]:
        if limit <= 0 or self._latest is None:
            return []
        return [dict(self._latest)]

    async def stream(self, limit: int = 1):
        if limit > 0 and self._latest is not None:
            yield self._encode(self._latest)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(queue)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield self._encode(event)
        finally:
            self._subscribers.discard(queue)

    def _publish(self, payload: dict[str, Any]) -> None:
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for subscriber in self._subscribers:
            try:
                subscriber.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    subscriber.get_nowait()
                    subscriber.put_nowait(payload)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    stale.append(subscriber)
        for subscriber in stale:
            self._subscribers.discard(subscriber)

    @staticmethod
    def _encode(payload: dict[str, Any]) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"
