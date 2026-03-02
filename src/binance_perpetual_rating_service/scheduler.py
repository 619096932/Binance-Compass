from __future__ import annotations

import asyncio
from .analytics.prediction_service import PredictionService
from .analytics.rating_service import RatingService
from .config import AppConfig
from .execution_logs import ExecutionLogService
from .storage.jsonl_store import JsonlStore


class BackgroundScheduler:
    def __init__(
        self,
        config: AppConfig,
        store: JsonlStore,
        rating_service: RatingService,
        prediction_service: PredictionService,
        *,
        log_service: ExecutionLogService | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.rating_service = rating_service
        self.prediction_service = prediction_service
        self.log_service = log_service
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        cleanup_stats = await self.prediction_service.cleanup_legacy_artifacts()
        await self._log(
            task_type="scheduler",
            source="scheduler",
            phase="startup",
            status="running",
            message=(
                "后台调度器已启动，已完成预测旧产物清理: "
                f"profile {cleanup_stats['removed_profiles']} 个，"
                f"历史文件 {cleanup_stats['touched_history_files']} 个，"
                f"历史记录 {cleanup_stats['removed_history_records']} 条"
            ),
        )
        self._tasks = [
            asyncio.create_task(self._rating_loop()),
            asyncio.create_task(self._cleanup_loop()),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    async def _rating_loop(self) -> None:
        while True:
            task_id = self._new_task_id("rating_refresh")
            try:
                await self.rating_service.refresh_now(task_id=task_id, task_type="rating_refresh", source="scheduler")
            except Exception as exc:
                await self._log(
                    task_id=task_id,
                    task_type="rating_refresh",
                    source="scheduler",
                    phase="refresh_error",
                    status="failed",
                    level="error",
                    message=f"实时评级刷新失败: {exc}",
                )
            await asyncio.sleep(max(self.config.rating.auto_analyze_interval_mins, 1) * 60)

    async def _cleanup_loop(self) -> None:
        while True:
            task_id = self._new_task_id("cleanup")
            try:
                await self._log(
                    task_id=task_id,
                    task_type="cleanup",
                    source="scheduler",
                    phase="cleanup_start",
                    status="running",
                    message="开始清理过期 JSONL 与模型目录",
                )
                await self.store.sweep(self.config.storage.data_root)
                expired_profiles = self.prediction_service.cleanup_expired_profiles()
                cleanup_stats = await self.prediction_service.cleanup_invalid_prediction_history()
                await self._log(
                    task_id=task_id,
                    task_type="cleanup",
                    source="scheduler",
                    phase="cleanup_done",
                    status="completed",
                    message=(
                        "过期数据清理完成，"
                        f"删除 profile {expired_profiles} 个，"
                        f"重写历史文件 {cleanup_stats['touched_files']} 个，"
                        f"清除历史记录 {cleanup_stats['removed_records']} 条"
                    ),
                )
            except Exception as exc:
                await self._log(
                    task_id=task_id,
                    task_type="cleanup",
                    source="scheduler",
                    phase="cleanup_error",
                    status="failed",
                    level="error",
                    message=f"清理任务失败: {exc}",
                )
            await asyncio.sleep(max(self.config.storage.sweep_interval_mins, 5) * 60)

    def _new_task_id(self, task_type: str) -> str | None:
        if self.log_service is None:
            return None
        return self.log_service.new_task_id(task_type)

    async def _log(
        self,
        *,
        task_type: str,
        source: str,
        message: str,
        task_id: str | None = None,
        level: str = "info",
        phase: str | None = None,
        status: str | None = None,
    ) -> None:
        if self.log_service is None:
            return
        await self.log_service.emit(
            task_id=task_id or self.log_service.new_task_id(task_type),
            task_type=task_type,
            source=source,
            level=level,
            phase=phase,
            status=status,
            message=message,
        )
