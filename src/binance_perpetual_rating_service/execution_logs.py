from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import AppConfig
from .storage.jsonl_store import JsonlStore, ensure_ts


class ExecutionLogService:
    def __init__(self, config: AppConfig, store: JsonlStore) -> None:
        self.config = config
        self.store = store
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._write_lock = asyncio.Lock()

    def new_task_id(self, task_type: str) -> str:
        normalized = task_type.strip().replace(" ", "_").lower() or "task"
        return f"{normalized}-{uuid4().hex[:12]}"

    async def emit(
        self,
        *,
        task_id: str,
        task_type: str,
        message: str,
        level: str = "info",
        phase: str | None = None,
        source: str = "system",
        status: str | None = None,
        progress_current: int | None = None,
        progress_total: int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event = {
            "ts": ensure_ts(),
            "task_id": task_id,
            "task_type": task_type,
            "source": source,
            "level": level,
            "phase": phase,
            "status": status,
            "progress_current": progress_current,
            "progress_total": progress_total,
            "message": message,
            "meta": meta or {},
        }
        await self._append_event(self.config.storage.execution_log_path, event)
        self._publish(event)
        return event

    async def recent(
        self,
        *,
        limit: int = 100,
        task_id: str | None = None,
        task_type: str | None = None,
        source: str | None = None,
    ) -> list[dict[str, Any]]:
        records = await self.store.read(self.config.storage.execution_log_path)
        filtered = [record for record in records if self._matches(record, task_id=task_id, task_type=task_type, source=source)]
        if limit <= 0:
            return filtered
        return filtered[-limit:]

    async def stream(
        self,
        *,
        task_id: str | None = None,
        task_type: str | None = None,
        source: str | None = None,
        limit: int = 100,
    ):
        if limit > 0:
            for event in await self.recent(limit=limit, task_id=task_id, task_type=task_type, source=source):
                yield self._encode_sse(event)

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(queue)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if not self._matches(event, task_id=task_id, task_type=task_type, source=source):
                    continue
                yield self._encode_sse(event)
        finally:
            self._subscribers.discard(queue)

    def _publish(self, event: dict[str, Any]) -> None:
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    async def _append_event(self, path: Path, event: dict[str, Any]) -> None:
        async with self._write_lock:
            await asyncio.to_thread(self._append_event_sync, path, event)

    @staticmethod
    def _append_event_sync(path: Path, event: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")

    @staticmethod
    def _matches(
        event: dict[str, Any],
        *,
        task_id: str | None,
        task_type: str | None,
        source: str | None,
    ) -> bool:
        if task_id and event.get("task_id") != task_id:
            return False
        if task_type and event.get("task_type") != task_type:
            return False
        if source and event.get("source") != source:
            return False
        return True

    @staticmethod
    def _encode_sse(event: dict[str, Any]) -> str:
        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        return f"data: {payload}\n\n"
