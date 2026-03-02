from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore


class JsonlStoreTest(unittest.IsolatedAsyncioTestCase):
    async def test_append_prunes_expired_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = JsonlStore(retention_days=3)
            path = Path(tmpdir) / "history.jsonl"
            old_ts = (datetime.now(tz=timezone.utc) - timedelta(days=4)).isoformat()
            new_ts = datetime.now(tz=timezone.utc).isoformat()
            await store.append(path, [{"ts": old_ts, "value": 1}, {"ts": new_ts, "value": 2}])
            records = await store.read(path)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["value"], 2)


if __name__ == "__main__":
    unittest.main()
