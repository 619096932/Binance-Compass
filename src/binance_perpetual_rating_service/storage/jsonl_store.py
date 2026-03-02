from __future__ import annotations

import asyncio
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


def ensure_ts(value: str | datetime | None = None) -> str:
    if value is None:
        return utc_now().isoformat()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return value


def parse_ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class JsonlStore:
    def __init__(self, retention_days: int) -> None:
        self.retention = timedelta(days=retention_days)
        self._locks: dict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def append(self, path: Path, records: Iterable[dict[str, Any]], timestamp_key: str = "ts") -> list[dict[str, Any]]:
        lock = self._locks[path]
        async with lock:
            existing = await asyncio.to_thread(self._load_lines, path)
            existing.extend(records)
            compacted = self._compact_records(existing, timestamp_key)
            await asyncio.to_thread(self._write_lines, path, compacted)
            return compacted

    async def overwrite(self, path: Path, records: Iterable[dict[str, Any]], timestamp_key: str = "ts") -> list[dict[str, Any]]:
        lock = self._locks[path]
        async with lock:
            compacted = self._compact_records(list(records), timestamp_key)
            await asyncio.to_thread(self._write_lines, path, compacted)
            return compacted

    async def read(self, path: Path, timestamp_key: str = "ts") -> list[dict[str, Any]]:
        lock = self._locks[path]
        async with lock:
            records = await asyncio.to_thread(self._load_lines, path)
            compacted = self._compact_records(records, timestamp_key)
            if len(compacted) != len(records):
                await asyncio.to_thread(self._write_lines, path, compacted)
            return compacted

    async def latest(self, path: Path, timestamp_key: str = "ts") -> dict[str, Any] | None:
        records = await self.read(path, timestamp_key)
        if not records:
            return None
        return records[-1]

    async def sweep(self, root: Path, timestamp_key: str = "ts") -> None:
        if not root.exists():
            return
        for path in root.rglob("*.jsonl"):
            await self.read(path, timestamp_key)

    def _compact_records(self, records: list[dict[str, Any]], timestamp_key: str) -> list[dict[str, Any]]:
        cutoff = utc_now() - self.retention
        compacted: list[dict[str, Any]] = []
        for record in records:
            stamp = record.get(timestamp_key)
            if not stamp:
                continue
            if parse_ts(str(stamp)) >= cutoff:
                compacted.append(record)
        compacted.sort(key=lambda item: item[timestamp_key])
        return compacted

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
    def _write_lines(path: Path, records: list[dict[str, Any]]) -> None:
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
