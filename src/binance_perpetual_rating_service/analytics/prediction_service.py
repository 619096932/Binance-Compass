from __future__ import annotations

import asyncio
import json
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

from ..clients.binance import BinanceFuturesClient
from ..config import AppConfig
from ..domain import Candle, PredictionResult
from ..execution_logs import ExecutionLogService
from ..storage.jsonl_store import JsonlStore, ensure_ts, parse_ts, utc_now
from ..timeframes import interval_to_minutes, interval_to_seconds
from .indicators import atr_value, bollinger_position, clamp, macd, mean, recent_volatility, rsi, volume_ratio
from .lightgbm_model import TrainedModelBundle, fit_scaler, train_lightgbm_model


FEATURE_ORDER = [
    "rsi",
    "atr",
    "macd",
    "macd_signal",
    "macd_hist",
    "bb_position",
    "volatility",
    "volatility_current",
    "volume_ratio",
    "past_return_1bar",
    "past_return_4bars",
    "atr_ratio",
    "vol_breakout",
]


class PredictionService:
    def __init__(
        self,
        config: AppConfig,
        store: JsonlStore,
        client: BinanceFuturesClient,
        *,
        log_service: ExecutionLogService | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.client = client
        self.log_service = log_service
        self._prediction_locks: dict[str, asyncio.Lock] = {}

    async def predict_batch(
        self,
        symbols: list[str],
        intervals: list[str],
        *,
        task_id: str | None = None,
        task_type: str = "predict_batch",
        source: str = "manual_api",
    ) -> list[PredictionResult]:
        cleaned_symbols = sorted({symbol.upper() for symbol in symbols if symbol})
        cleaned_intervals = sorted({interval for interval in intervals if interval})
        task_id = task_id or self._new_task_id(task_type)
        semaphore = asyncio.Semaphore(self.config.predict.prediction_workers)
        completed = 0
        completed_lock = asyncio.Lock()
        total_jobs = len(cleaned_symbols) * len(cleaned_intervals)

        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="batch_start",
            status="running",
            progress_current=0,
            progress_total=total_jobs,
            message=(
                f"开始批量预测: {len(cleaned_symbols)} 个交易对 x {len(cleaned_intervals)} 个周期 = {total_jobs} 个任务"
            ),
            meta={"symbols": cleaned_symbols, "intervals": cleaned_intervals},
        )

        async def _worker(order: int, symbol: str, interval: str) -> PredictionResult:
            nonlocal completed
            async with semaphore:
                await self._log(
                    task_id=task_id,
                    task_type=task_type,
                    source=source,
                    phase="symbol_start",
                    status="running",
                    progress_current=completed,
                    progress_total=total_jobs,
                    message=f"开始处理 {symbol} {interval} ({order}/{total_jobs})",
                    meta={"symbol": symbol, "interval": interval, "order": order},
                )
                try:
                    result = await self.predict_one(
                        symbol,
                        interval,
                        task_id=task_id,
                        task_type=task_type,
                        source=source,
                    )
                except Exception as exc:
                    result = self._error_result(symbol, interval, str(exc))
                async with completed_lock:
                    completed_now = completed + 1
                    completed = completed_now
                await self._log(
                    task_id=task_id,
                    task_type=task_type,
                    source=source,
                    phase="symbol_done",
                    status="running",
                    progress_current=completed_now,
                    progress_total=total_jobs,
                    message=(
                        f"{symbol} {interval} 完成: {result.risk_level} "
                        f"(暴涨 {result.surge_prob:.1f}%, 暴跌 {result.crash_prob:.1f}%)"
                    ),
                    meta={
                        "symbol": symbol,
                        "interval": interval,
                        "result_status": result.status,
                        "risk_level": result.risk_level,
                    },
                    level="error" if result.status == "error" else "info",
                )
                return result

        tasks = [
            asyncio.create_task(_worker(order, symbol, interval))
            for order, (symbol, interval) in enumerate(
                ((symbol, interval) for symbol in cleaned_symbols for interval in cleaned_intervals),
                start=1,
            )
        ]
        results = await asyncio.gather(*tasks)
        results.sort(key=lambda item: (item.symbol, interval_to_minutes(item.interval)))
        success_count = sum(1 for item in results if item.status == "ok")
        error_count = sum(1 for item in results if item.status == "error")
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="batch_done",
            status="completed",
            progress_current=total_jobs,
            progress_total=total_jobs,
            message=(
                f"批量预测完成: 成功 {success_count}，失败 {error_count}"
            ),
            meta={
                "success_count": success_count,
                "error_count": error_count,
            },
            level="error" if error_count else "info",
        )
        return results

    async def warm_universe(self, symbols: list[str], intervals: list[str]) -> None:
        try:
            await self.predict_batch(
                symbols,
                intervals,
                task_type="warm_prediction",
                source="rating_refresh",
            )
        except Exception:
            return

    async def get_latest_predictions_map(self, symbols: list[str], interval: str) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        freshness = timedelta(seconds=max(interval_to_seconds(interval) * 2, 120))
        for symbol in symbols:
            path = self._history_path(symbol, interval)
            latest = await self.store.latest(path)
            if latest is None:
                continue
            if str(latest.get("status", "ok")) != "ok":
                continue
            if parse_ts(str(latest.get("generated_at", latest["ts"]))) < utc_now() - freshness:
                continue
            if not self._matches_active_profile(latest, symbol, interval):
                continue
            result[symbol] = latest
        return result

    def cleanup_expired_profiles(self) -> int:
        root = self.config.storage.prediction_model_dir
        if not root.exists():
            return 0
        removed = 0
        for symbol_dir in root.iterdir():
            if not symbol_dir.is_dir():
                continue
            for interval_dir in symbol_dir.iterdir():
                if not interval_dir.is_dir():
                    continue
                removed += self._cleanup_old_profiles(symbol_dir.name, interval_dir.name, exclude=Path("__none__"))
        return removed

    def cleanup_invalid_profiles(self) -> int:
        root = self.config.storage.prediction_model_dir
        if not root.exists():
            return 0
        removed = 0
        for manifest_path in root.glob("*/*/profile_*/manifest.json"):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                shutil.rmtree(manifest_path.parent, ignore_errors=True)
                removed += 1
                continue
            if self._profile_requires_purge(manifest_path.parent, manifest):
                shutil.rmtree(manifest_path.parent, ignore_errors=True)
                removed += 1
                continue
            removed += self._remove_legacy_profile_files(manifest_path.parent)
        return removed

    async def cleanup_invalid_prediction_history(self) -> dict[str, int]:
        root = self.config.storage.prediction_history_dir
        if not root.exists():
            return {"touched_files": 0, "removed_records": 0}
        touched_files = 0
        removed_records = 0
        for path in root.glob("*.jsonl"):
            records = await self.store.read(path)
            filtered = [record for record in records if self._is_valid_prediction_cache_record(record)]
            diff = len(records) - len(filtered)
            if diff <= 0:
                continue
            touched_files += 1
            removed_records += diff
            await self.store.overwrite(path, filtered)
        return {"touched_files": touched_files, "removed_records": removed_records}

    async def cleanup_legacy_artifacts(self) -> dict[str, int]:
        removed_profiles = self.cleanup_invalid_profiles()
        history_stats = await self.cleanup_invalid_prediction_history()
        return {
            "removed_profiles": removed_profiles,
            "touched_history_files": history_stats["touched_files"],
            "removed_history_records": history_stats["removed_records"],
        }

    async def predict_one(
        self,
        symbol: str,
        interval: str,
        *,
        task_id: str | None = None,
        task_type: str = "predict_batch",
        source: str = "manual_api",
    ) -> PredictionResult:
        cache_key = f"{symbol}:{interval}"
        lock = self._prediction_locks.setdefault(cache_key, asyncio.Lock())
        async with lock:
            bundle, manifest = await self._ensure_model(
                symbol,
                interval,
                task_id=task_id,
                task_type=task_type,
                source=source,
            )
            await self._log(
                task_id=task_id,
                task_type=task_type,
                source=source,
                phase="latest_data_fetch",
                status="running",
                message=f"拉取最新 K 线: {symbol} {interval}",
                meta={"symbol": symbol, "interval": interval},
            )
            candles = await self.client.get_klines(
                symbol,
                interval,
                max(120, self.config.predict.look_ahead_bars + 80),
                cache_ttl_seconds=3,
            )
            latest_feature = self._extract_latest_feature(candles)
            if latest_feature is None:
                result = self._rule_fallback(symbol, interval, {}, hist_confidence=0, model_profile="fallback")
                self._attach_result_metadata(result, interval=interval, manifest=manifest, candles=candles)
                return result

            await self._log(
                task_id=task_id,
                task_type=task_type,
                source=source,
                phase="realtime_inference",
                status="running",
                message=f"使用当前 K 线执行实时推理: {symbol} {interval}",
                meta={
                    "symbol": symbol,
                    "interval": interval,
                    "feature_open_time": candles[-1].open_time.isoformat() if candles else None,
                },
            )

            source = "model"
            if bundle is None:
                result = self._rule_fallback(
                    symbol,
                    interval,
                    latest_feature,
                    hist_confidence=latest_feature["hist_confidence"],
                    model_profile=manifest.get("config_hash", "fallback") if manifest else "fallback",
                )
            else:
                scaler = bundle.scaler
                transformed = scaler.transform(latest_feature)
                if _is_placeholder(bundle):
                    source = "rule_fallback"
                    result = self._rule_fallback(
                        symbol,
                        interval,
                        latest_feature,
                        hist_confidence=latest_feature["hist_confidence"],
                        model_profile=manifest.get("config_hash", "fallback"),
                    )
                else:
                    surge_prob = clamp(bundle.surge_model.predict_probability(transformed) * 100.0, 0.0, 100.0)
                    crash_prob = clamp(bundle.crash_model.predict_probability(transformed) * 100.0, 0.0, 100.0)
                    result = PredictionResult(
                        symbol=symbol,
                        interval=interval,
                        surge_prob=surge_prob,
                        crash_prob=crash_prob,
                        risk_level=_risk_level(surge_prob, crash_prob),
                        rsi=latest_feature["rsi"],
                        vol_breakout=latest_feature["vol_breakout"],
                        hist_confidence=latest_feature["hist_confidence"],
                        source=source,
                        model_profile=manifest.get("config_hash", "fallback"),
                        diagnostics=latest_feature,
                    )
            self._attach_result_metadata(result, interval=interval, manifest=manifest, candles=candles)
            await self.store.append(self._history_path(symbol, interval), [self._result_record(result)])
            return result

    async def _ensure_model(
        self,
        symbol: str,
        interval: str,
        *,
        task_id: str | None = None,
        task_type: str = "predict_batch",
        source: str = "manual_api",
    ) -> tuple[TrainedModelBundle | None, dict[str, Any] | None]:
        profile_dir = self._profile_dir(symbol, interval)
        manifest_path = profile_dir / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not self._manifest_expired(manifest):
                try:
                    valid_until = self._manifest_valid_until(manifest)
                    await self._log(
                        task_id=task_id,
                        task_type=task_type,
                        source=source,
                        phase="model_cache_hit",
                        status="running",
                        message=(
                            f"命中历史样本/模型 profile: {symbol} {interval} "
                            f"{manifest.get('config_hash', 'unknown')}"
                        ),
                        meta={
                            "symbol": symbol,
                            "interval": interval,
                            "config_hash": manifest.get("config_hash"),
                            "training_samples": manifest.get("training_samples"),
                            "train_data_end_time": manifest.get("train_data_end_time"),
                            "profile_valid_until": valid_until,
                        },
                    )
                    return TrainedModelBundle.load(profile_dir), manifest
                except FileNotFoundError:
                    pass
            else:
                await self._log(
                    task_id=task_id,
                    task_type=task_type,
                    source=source,
                    phase="model_cache_expired",
                    status="running",
                    message=f"profile 已过期，开始重建历史样本: {symbol} {interval}",
                    meta={
                        "symbol": symbol,
                        "interval": interval,
                        "config_hash": manifest.get("config_hash"),
                        "train_data_end_time": manifest.get("train_data_end_time"),
                        "profile_valid_until": self._manifest_valid_until(manifest),
                    },
                    level="warn",
                )

        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="model_training_prepare",
            status="running",
            message=(
                f"准备重建历史样本并训练模型: {symbol} {interval}，需要加载 "
                f"{self.config.predict.train_window_bars + self.config.predict.look_ahead_bars + 80} 根 K 线"
            ),
            meta={"symbol": symbol, "interval": interval},
        )
        candles = await self.client.get_klines(
            symbol,
            interval,
            self.config.predict.train_window_bars + self.config.predict.look_ahead_bars + 80,
            cache_ttl_seconds=15,
        )
        dataset = self._build_dataset(candles)
        train_data_start_time = candles[0].open_time.isoformat() if candles else ensure_ts()
        train_data_end_time = self._kline_close_time(candles[-1], interval).isoformat() if candles else ensure_ts()
        if len(dataset) < 100:
            await self._log(
                task_id=task_id,
                task_type=task_type,
                source=source,
                phase="model_training_skipped",
                status="running",
                message=f"{symbol} {interval} 可用训练样本不足，回退规则模型 ({len(dataset)} 条)",
                meta={"symbol": symbol, "interval": interval, "training_samples": len(dataset)},
                level="warn",
            )
            manifest = self._build_manifest(
                symbol,
                interval,
                dataset,
                trained_at=ensure_ts(),
                train_data_start_time=train_data_start_time,
                train_data_end_time=train_data_end_time,
            )
            return None, manifest
        samples = [item["features"] for item in dataset]
        scaler = fit_scaler(samples, FEATURE_ORDER)
        transformed = [scaler.transform(sample) for sample in samples]
        crash_labels = [item["crash_label"] for item in dataset]
        surge_labels = [item["surge_label"] for item in dataset]
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="model_training_fit",
            status="running",
            message=(
                f"开始训练 {symbol} {interval}: 样本 {len(dataset)}，"
                f"暴涨正样本 {sum(surge_labels)}，暴跌正样本 {sum(crash_labels)}"
            ),
            meta={
                "symbol": symbol,
                "interval": interval,
                "training_samples": len(dataset),
                "surge_positive": sum(surge_labels),
                "crash_positive": sum(crash_labels),
            },
        )
        crash_model = train_lightgbm_model(transformed, crash_labels, FEATURE_ORDER)
        surge_model = train_lightgbm_model(transformed, surge_labels, FEATURE_ORDER)
        bundle = TrainedModelBundle(scaler=scaler, crash_model=crash_model, surge_model=surge_model)
        trained_at = ensure_ts()
        manifest = self._build_manifest(
            symbol,
            interval,
            dataset,
            trained_at,
            train_data_start_time,
            train_data_end_time,
        )
        bundle.save(profile_dir, manifest)
        self._cleanup_old_profiles(symbol, interval, exclude=profile_dir)
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="model_training_done",
            status="running",
            message=(
                f"模型训练完成: {symbol} {interval} -> {manifest['config_hash']} "
                f"(样本截止 {manifest['train_data_end_time']})"
            ),
            meta={
                "symbol": symbol,
                "interval": interval,
                "config_hash": manifest["config_hash"],
                "training_samples": len(dataset),
                "train_data_start_time": manifest["train_data_start_time"],
                "train_data_end_time": manifest["train_data_end_time"],
                "profile_valid_until": manifest["profile_valid_until"],
            },
        )
        return bundle, manifest

    def _build_dataset(self, candles: list[Candle]) -> list[dict[str, Any]]:
        look_ahead = self.config.predict.look_ahead_bars
        start_index = 60
        dataset: list[dict[str, Any]] = []
        for idx in range(start_index, len(candles) - look_ahead):
            features = self._extract_features_at(candles, idx)
            if features is None:
                continue
            current_close = candles[idx].close
            future_close = candles[idx + look_ahead].close
            future_return_pct = ((future_close / current_close) - 1.0) * 100.0 if current_close else 0.0
            dataset.append(
                {
                    "features": features,
                    "crash_label": 1 if future_return_pct <= self.config.predict.crash_threshold_pct else 0,
                    "surge_label": 1 if future_return_pct >= self.config.predict.surge_threshold_pct else 0,
                }
            )
        self._attach_hist_confidence(dataset)
        return dataset[-self.config.predict.train_window_bars :]

    def _extract_latest_feature(self, candles: list[Candle]) -> dict[str, float] | None:
        if len(candles) <= 60:
            return None
        latest = self._extract_features_at(candles, len(candles) - 1)
        if latest is None:
            return None
        history: list[dict[str, float]] = []
        for idx in range(max(60, len(candles) - 301), len(candles) - 1):
            sample = self._extract_features_at(candles, idx)
            if sample is not None:
                history.append(sample)
        latest["hist_confidence"] = _similar_sample_count(history, latest)
        return latest

    def _extract_features_at(self, candles: list[Candle], index: int) -> dict[str, float] | None:
        if index < 60:
            return None
        window = candles[index - 60 : index + 1]
        closes = [item.close for item in window]
        volumes = [item.volume for item in window]
        atr_now = atr_value(window, period=14)
        atr_series = [atr_value(window[max(0, pos - 20) : pos + 1], period=14) for pos in range(20, len(window))]
        atr_mean = mean([value for value in atr_series if value > 0]) or atr_now or 1.0
        volatility_long = recent_volatility(closes, window=20)
        volatility_short = recent_volatility(closes, window=5)
        feature = {
            "rsi": rsi(closes, period=14),
            "atr": atr_now,
            "macd": 0.0,
            "macd_signal": 0.0,
            "macd_hist": 0.0,
            "bb_position": bollinger_position(closes, period=20, std_multiplier=2.0),
            "volatility": volatility_long,
            "volatility_current": volatility_short,
            "volume_ratio": volume_ratio(volumes, window=20),
            "past_return_1bar": _past_return(closes, 1),
            "past_return_4bars": _past_return(closes, 4),
            "atr_ratio": atr_now / atr_mean if atr_mean else 1.0,
            "vol_breakout": volatility_short / volatility_long if volatility_long > 0 else 1.0,
            "hist_confidence": 0,
        }
        feature["macd"], feature["macd_signal"], feature["macd_hist"] = macd(closes)
        return feature

    def _attach_hist_confidence(self, dataset: list[dict[str, Any]]) -> None:
        for idx, row in enumerate(dataset):
            row["features"]["hist_confidence"] = _similar_sample_count(
                [item["features"] for item in dataset[max(0, idx - 300) : idx]],
                row["features"],
            )

    def _rule_fallback(
        self,
        symbol: str,
        interval: str,
        features: dict[str, float],
        *,
        hist_confidence: int,
        model_profile: str,
    ) -> PredictionResult:
        rsi_value = features.get("rsi", 50.0)
        macd_hist = features.get("macd_hist", 0.0)
        volume_boost = features.get("volume_ratio", 1.0) - 1.0
        vol_breakout = features.get("vol_breakout", 1.0)
        past_return_4 = features.get("past_return_4bars", 0.0)
        bb_position = features.get("bb_position", 0.5)
        bullish_bias = 0.0
        bearish_bias = 0.0
        bullish_bias += clamp((rsi_value - 50.0) / 18.0, -1.5, 1.5)
        bearish_bias += clamp((50.0 - rsi_value) / 18.0, -1.5, 1.5)
        bullish_bias += clamp(macd_hist * 40.0, -1.5, 1.5)
        bearish_bias += clamp(-macd_hist * 40.0, -1.5, 1.5)
        bullish_bias += clamp(past_return_4 * 20.0, -1.0, 1.0)
        bearish_bias += clamp(-past_return_4 * 20.0, -1.0, 1.0)
        bullish_bias += clamp(volume_boost, -0.5, 1.0)
        bearish_bias += clamp(volume_boost * max(-past_return_4, 0.0) * 6.0, 0.0, 1.2)
        bullish_bias += clamp((bb_position - 0.5) * 2.0, -1.0, 1.0)
        bearish_bias += clamp((0.5 - bb_position) * 2.0, -1.0, 1.0)
        bullish_bias += clamp((vol_breakout - 1.0) * max(past_return_4, 0.0) * 8.0, 0.0, 1.2)
        bearish_bias += clamp((vol_breakout - 1.0) * max(-past_return_4, 0.0) * 8.0, 0.0, 1.2)
        surge_prob = clamp(18.0 + bullish_bias * 18.0, 0.0, 95.0)
        crash_prob = clamp(18.0 + bearish_bias * 18.0, 0.0, 95.0)
        return PredictionResult(
            symbol=symbol,
            interval=interval,
            surge_prob=surge_prob,
            crash_prob=crash_prob,
            risk_level=_risk_level(surge_prob, crash_prob),
            rsi=rsi_value,
            vol_breakout=vol_breakout,
            hist_confidence=hist_confidence,
            source="rule_fallback",
            model_profile=model_profile,
            diagnostics=features,
        )

    def _build_manifest(
        self,
        symbol: str,
        interval: str,
        dataset: list[dict[str, Any]],
        trained_at: str,
        train_data_start_time: str,
        train_data_end_time: str,
    ) -> dict[str, Any]:
        interval_minutes = interval_to_minutes(interval)
        profile_valid_until = (
            parse_ts(train_data_end_time) + timedelta(minutes=interval_minutes * self.config.predict.max_age_bars)
        ).isoformat()
        return {
            "symbol": symbol,
            "interval": interval,
            "model_type": "lightgbm",
            "interval_minutes": interval_minutes,
            "train_window_bars": self.config.predict.train_window_bars,
            "look_ahead_bars": self.config.predict.look_ahead_bars,
            "crash_threshold_pct": self.config.predict.crash_threshold_pct,
            "surge_threshold_pct": self.config.predict.surge_threshold_pct,
            "max_age_bars": self.config.predict.max_age_bars,
            "feature_version": self.config.predict.feature_version,
            "label_version": self.config.predict.label_version,
            "trained_at": trained_at,
            "train_data_start_time": train_data_start_time,
            "train_data_end_time": train_data_end_time,
            "profile_valid_until": profile_valid_until,
            "config_hash": self.config.predict.config_hash(symbol, interval),
            "training_samples": len(dataset),
        }

    def _manifest_expired(self, manifest: dict[str, Any]) -> bool:
        valid_until = self._manifest_valid_until(manifest)
        return parse_ts(valid_until) <= utc_now()

    def _profile_dir(self, symbol: str, interval: str) -> Path:
        config_hash = self.config.predict.config_hash(symbol, interval)
        return self.config.storage.prediction_model_dir / symbol / interval / f"profile_{config_hash}"

    def _history_path(self, symbol: str, interval: str) -> Path:
        return self.config.storage.prediction_history_dir / f"{symbol}__{interval}.jsonl"

    def _result_record(self, result: PredictionResult) -> dict[str, Any]:
        return {
            "ts": result.generated_at or ensure_ts(),
            "symbol": result.symbol,
            "interval": result.interval,
            "surge_prob": round(result.surge_prob, 4),
            "crash_prob": round(result.crash_prob, 4),
            "risk_level": result.risk_level,
            "rsi": round(result.rsi, 6),
            "vol_breakout": round(result.vol_breakout, 6),
            "hist_confidence": result.hist_confidence,
            "source": result.source,
            "model_profile": result.model_profile,
            "status": result.status,
            "error": result.error,
            "generated_at": result.generated_at,
            "feature_open_time": result.feature_open_time,
            "feature_close_time": result.feature_close_time,
            "profile_trained_at": result.profile_trained_at,
            "profile_data_end_time": result.profile_data_end_time,
            "profile_valid_until": result.profile_valid_until,
            "diagnostics": result.diagnostics,
        }

    async def _load_latest_prediction_result(self, symbol: str, interval: str) -> PredictionResult | None:
        latest = await self.store.latest(self._history_path(symbol, interval))
        if latest is None:
            return None
        if not self._matches_active_profile(latest, symbol, interval):
            return None
        return PredictionResult(
            symbol=latest["symbol"],
            interval=latest["interval"],
            surge_prob=float(latest["surge_prob"]),
            crash_prob=float(latest["crash_prob"]),
            risk_level=str(latest["risk_level"]),
            rsi=float(latest["rsi"]),
            vol_breakout=float(latest["vol_breakout"]),
            hist_confidence=int(latest["hist_confidence"]),
            source=str(latest.get("source", "history")),
            model_profile=str(latest.get("model_profile", "history")),
            status=str(latest.get("status", "ok")),
            error=latest.get("error"),
            generated_at=latest.get("generated_at"),
            feature_open_time=latest.get("feature_open_time"),
            feature_close_time=latest.get("feature_close_time"),
            profile_trained_at=latest.get("profile_trained_at"),
            profile_data_end_time=latest.get("profile_data_end_time"),
            profile_valid_until=latest.get("profile_valid_until"),
            diagnostics=dict(latest.get("diagnostics", {})),
        )

    def _error_result(self, symbol: str, interval: str, error: str) -> PredictionResult:
        return PredictionResult(
            symbol=symbol,
            interval=interval,
            surge_prob=0.0,
            crash_prob=0.0,
            risk_level="NEUTRAL",
            rsi=0.0,
            vol_breakout=0.0,
            hist_confidence=0,
            source="error",
            model_profile="error",
            status="error",
            error=error,
            generated_at=ensure_ts(),
            diagnostics={},
        )

    def _cleanup_old_profiles(self, symbol: str, interval: str, exclude: Path) -> int:
        root = self.config.storage.prediction_model_dir / symbol / interval
        if not root.exists():
            return 0
        cutoff = utc_now() - timedelta(days=self.config.storage.retention_days)
        removed = 0
        for path in root.glob("profile_*"):
            if path == exclude:
                continue
            manifest_path = path / "manifest.json"
            if not manifest_path.exists():
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if self._profile_requires_purge(path, manifest) or parse_ts(manifest["trained_at"]) < cutoff:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
                continue
            removed += self._remove_legacy_profile_files(path)
        return removed

    def _matches_active_profile(self, record: dict[str, Any], symbol: str, interval: str) -> bool:
        model_profile = str(record.get("model_profile", ""))
        if model_profile in {"fallback", "error"}:
            return True
        return model_profile == self.config.predict.config_hash(symbol, interval)

    @staticmethod
    def _manifest_has_invalid_thresholds(manifest: dict[str, Any]) -> bool:
        surge_threshold = float(manifest.get("surge_threshold_pct", 0.0))
        crash_threshold = float(manifest.get("crash_threshold_pct", 0.0))
        return surge_threshold <= 0.0 or crash_threshold >= 0.0

    def _profile_requires_purge(self, profile_dir: Path, manifest: dict[str, Any]) -> bool:
        if self._manifest_has_invalid_thresholds(manifest):
            return True
        if manifest.get("model_type") != "lightgbm":
            return True
        required_fields = ("config_hash", "trained_at", "train_data_end_time", "profile_valid_until")
        if any(not manifest.get(field) for field in required_fields):
            return True
        required_files = ("manifest.json", "scaler.pkl", "crash_model.pkl", "surge_model.pkl")
        if any(not (profile_dir / filename).exists() for filename in required_files):
            return True
        try:
            parse_ts(str(manifest["trained_at"]))
            parse_ts(str(manifest["train_data_end_time"]))
            parse_ts(str(self._manifest_valid_until(manifest)))
        except (TypeError, ValueError):
            return True
        return False

    @staticmethod
    def _remove_legacy_profile_files(profile_dir: Path) -> int:
        removed = 0
        for filename in ("scaler.json", "crash_model.json", "surge_model.json"):
            path = profile_dir / filename
            if path.exists():
                path.unlink()
                removed += 1
        return removed

    def _is_valid_prediction_cache_record(self, record: dict[str, Any]) -> bool:
        if str(record.get("status", "ok")) != "ok":
            return False
        if str(record.get("source", "")) == "stale_cache":
            return False
        if not record.get("generated_at"):
            return False
        if not record.get("feature_open_time") or not record.get("feature_close_time"):
            return False

        model_profile = str(record.get("model_profile", ""))
        if model_profile in {"", "history", "error"}:
            return False
        if model_profile != "fallback":
            symbol = str(record.get("symbol", ""))
            interval = str(record.get("interval", ""))
            if not symbol or not interval:
                return False
            if model_profile != self.config.predict.config_hash(symbol, interval):
                return False
            profile_valid_until = record.get("profile_valid_until")
            if not profile_valid_until:
                return False
            try:
                if parse_ts(str(profile_valid_until)) <= utc_now():
                    return False
            except (TypeError, ValueError):
                return False
        return True

    def _manifest_valid_until(self, manifest: dict[str, Any]) -> str:
        explicit = manifest.get("profile_valid_until")
        if explicit:
            return str(explicit)
        base_time = str(manifest.get("train_data_end_time") or manifest.get("trained_at") or ensure_ts())
        valid_for = timedelta(
            minutes=int(manifest.get("interval_minutes", 0)) * int(manifest.get("max_age_bars", 0))
        )
        return (parse_ts(base_time) + valid_for).isoformat()

    def _attach_result_metadata(
        self,
        result: PredictionResult,
        *,
        interval: str,
        manifest: dict[str, Any] | None,
        candles: list[Candle],
    ) -> None:
        result.generated_at = ensure_ts()
        if candles:
            latest_candle = candles[-1]
            result.feature_open_time = latest_candle.open_time.isoformat()
            result.feature_close_time = self._kline_close_time(latest_candle, interval).isoformat()
        if manifest is not None:
            result.profile_trained_at = str(manifest.get("trained_at", "")) or None
            result.profile_data_end_time = str(manifest.get("train_data_end_time", "")) or None
            result.profile_valid_until = self._manifest_valid_until(manifest)

    def _kline_close_time(self, candle: Candle, interval: str):
        return candle.open_time + timedelta(seconds=interval_to_seconds(interval))

    def _new_task_id(self, task_type: str) -> str | None:
        if self.log_service is None:
            return None
        return self.log_service.new_task_id(task_type)

    async def _log(
        self,
        *,
        task_id: str | None,
        task_type: str,
        source: str,
        message: str,
        level: str = "info",
        phase: str | None = None,
        status: str | None = None,
        progress_current: int | None = None,
        progress_total: int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        if self.log_service is None or not task_id:
            return
        await self.log_service.emit(
            task_id=task_id,
            task_type=task_type,
            source=source,
            level=level,
            phase=phase,
            status=status,
            progress_current=progress_current,
            progress_total=progress_total,
            message=message,
            meta=meta,
        )


def _risk_level(surge_prob: float, crash_prob: float) -> str:
    if crash_prob >= 40.0 and crash_prob >= surge_prob:
        return "EXTREME"
    if surge_prob >= 40.0 and surge_prob >= crash_prob:
        return "SURGE"
    return "NEUTRAL"


def _is_placeholder(bundle: TrainedModelBundle) -> bool:
    for model in (bundle.crash_model, bundle.surge_model):
        if model.positive_count < 5 or model.negative_count < 10:
            return True
    return False


def _past_return(closes: list[float], bars: int) -> float:
    if len(closes) <= bars:
        return 0.0
    prev = closes[-bars - 1]
    if prev == 0:
        return 0.0
    return closes[-1] / prev - 1.0


def _similar_sample_count(history: list[dict[str, float]], latest: dict[str, float]) -> int:
    count = 0
    latest_return = latest.get("past_return_4bars", 0.0)
    latest_vol_break = latest.get("vol_breakout", 1.0)
    latest_sign = 1 if latest_return >= 0 else -1
    for sample in history:
        sample_return = sample.get("past_return_4bars", 0.0)
        sample_sign = 1 if sample_return >= 0 else -1
        if sample_sign != latest_sign:
            continue
        if abs(sample_return - latest_return) > 0.01:
            continue
        if abs(sample.get("vol_breakout", 1.0) - latest_vol_break) > 0.35:
            continue
        count += 1
    return count
