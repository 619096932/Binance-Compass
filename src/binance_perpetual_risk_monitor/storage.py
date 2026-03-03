from __future__ import annotations

import asyncio
import json
import os
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable

from .timeutils import ensure_ts, parse_ts, utc_now


class RiskJsonStore:
    def __init__(self, retention_days: int) -> None:
        self.retention = timedelta(days=retention_days)
        self._locks: dict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def append_jsonl(self, path: Path, records: Iterable[dict[str, Any]]) -> None:
        payload = list(records)
        if not payload:
            return
        lock = self._locks[path]
        async with lock:
            await asyncio.to_thread(self._append_lines, path, payload)

    async def read_recent_jsonl(self, path: Path, limit: int = 100) -> list[dict[str, Any]]:
        lock = self._locks[path]
        async with lock:
            records = await asyncio.to_thread(self._load_lines, path)
        records.sort(key=lambda item: item.get("ts", ""))
        if limit <= 0:
            return records
        return records[-limit:]

    async def write_json(self, path: Path, payload: Any) -> None:
        lock = self._locks[path]
        async with lock:
            await asyncio.to_thread(self._write_json_sync, path, payload)

    async def sweep(self, root: Path) -> None:
        if not root.exists():
            return
        for path in root.rglob("*.jsonl"):
            await self._sweep_file(path)

    async def _sweep_file(self, path: Path) -> None:
        lock = self._locks[path]
        async with lock:
            records = await asyncio.to_thread(self._load_lines, path)
            filtered = self._filter_live_records(records)
            await asyncio.to_thread(self._rewrite_lines, path, filtered)

    def _filter_live_records(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cutoff = utc_now() - self.retention
        result: list[dict[str, Any]] = []
        for record in records:
            stamp = record.get("ts")
            if not stamp:
                continue
            try:
                if parse_ts(str(stamp)) >= cutoff:
                    result.append(record)
            except ValueError:
                continue
        result.sort(key=lambda item: item["ts"])
        return result

    @staticmethod
    def _append_lines(path: Path, records: list[dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                payload = dict(record)
                payload.setdefault("ts", ensure_ts())
                handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                handle.write("\n")

    @staticmethod
    def _load_lines(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        result: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                raw = line.strip()
                if not raw:
                    continue
                result.append(json.loads(raw))
        return result

    @staticmethod
    def _rewrite_lines(path: Path, records: list[dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not records:
            if path.exists():
                path.unlink()
            return
        tmp_path = path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                handle.write("\n")
        os.replace(tmp_path, path)

    @staticmethod
    def _write_json_sync(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)

