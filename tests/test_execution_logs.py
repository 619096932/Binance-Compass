from __future__ import annotations

import tempfile
import unittest

from binance_perpetual_rating_service.config import AppConfig
from binance_perpetual_rating_service.execution_logs import ExecutionLogService
from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore


class ExecutionLogServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_recent_filters_by_task_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            config = AppConfig()
            config.storage.data_root = config.storage.data_root.__class__(tmpdir)
            config.ensure_directories()
            service = ExecutionLogService(config, JsonlStore(3))
            await service.emit(
                task_id="predict-1",
                task_type="predict_batch",
                source="manual_api",
                status="running",
                message="开始预测",
            )
            await service.emit(
                task_id="rating-1",
                task_type="rating_refresh",
                source="scheduler",
                status="completed",
                message="完成评级",
            )

            predict_logs = await service.recent(limit=10, task_type="predict_batch")
            self.assertEqual(len(predict_logs), 1)
            self.assertEqual(predict_logs[0]["task_id"], "predict-1")


if __name__ == "__main__":
    unittest.main()
