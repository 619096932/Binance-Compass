from __future__ import annotations

import asyncio
from datetime import timedelta
import math
from typing import Any

from fastapi import HTTPException

from ..clients.binance import BinanceFuturesClient
from ..config import AppConfig
from ..domain import AnalysisSignal, CoinScore, MarketRegime
from ..execution_logs import ExecutionLogService
from ..storage.jsonl_store import JsonlStore, ensure_ts, parse_ts, utc_now
from .indicators import (
    atr_ratio,
    bollinger_snapshot,
    clamp,
    latest_funding_rate,
    latest_momentum,
    mean,
    median_value,
    oi_change_24h,
    realized_volatility,
    score_to_centered_100,
    trend_strength,
    volume_zscore,
)


class RatingService:
    def __init__(
        self,
        config: AppConfig,
        store: JsonlStore,
        client: BinanceFuturesClient,
        prediction_service: Any | None = None,
        *,
        log_service: ExecutionLogService | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.client = client
        self.prediction_service = prediction_service
        self.log_service = log_service
        self._refresh_lock = asyncio.Lock()
        self._latest_snapshot: dict[str, Any] | None = None

    async def refresh_now(
        self,
        *,
        task_id: str | None = None,
        task_type: str = "rating_refresh",
        source: str = "scheduler",
    ) -> dict[str, Any]:
        async with self._refresh_lock:
            task_id = task_id or self._new_task_id(task_type)
            await self._log(
                task_id=task_id,
                task_type=task_type,
                source=source,
                phase="refresh_start",
                status="running",
                progress_current=0,
                progress_total=5,
                message="开始执行实时评级分析",
            )
            snapshot = await self._refresh_snapshot(task_id=task_id, task_type=task_type, source=source)
            self._latest_snapshot = snapshot
            if self.prediction_service and self.config.rating.warm_prediction_enabled:
                await self._log(
                    task_id=task_id,
                    task_type=task_type,
                    source=source,
                    phase="warm_prediction_schedule",
                    status="running",
                    progress_current=5,
                    progress_total=5,
                    message="评级完成，已触发后台预测预热",
                    meta={"interval": self.config.predict.bg_analyze_interval},
                )
                asyncio.create_task(
                    self.prediction_service.warm_universe(
                        snapshot["active_symbols"],
                        [self.config.predict.bg_analyze_interval],
                    )
                )
            await self._log(
                task_id=task_id,
                task_type=task_type,
                source=source,
                phase="refresh_done",
                status="completed",
                progress_current=5,
                progress_total=5,
                message=f"实时评级分析完成，共产出 {len(snapshot['active_symbols'])} 个交易对结果",
                meta={"active_symbol_count": len(snapshot["active_symbols"])},
            )
            return snapshot

    async def get_latest_snapshot(self) -> dict[str, Any] | None:
        if self._latest_snapshot is None:
            self._latest_snapshot = await self.store.latest(self.config.storage.rating_snapshot_path)
        return self._latest_snapshot

    async def require_latest_snapshot(self) -> dict[str, Any]:
        snapshot = await self.get_latest_snapshot()
        if snapshot is None:
            raise HTTPException(status_code=503, detail="分析服务尚未产出首轮结果，请稍后再试")
        return snapshot

    async def get_regime(self) -> dict[str, Any]:
        snapshot = await self.require_latest_snapshot()
        return snapshot["market_regime"]

    async def get_leaderboard(
        self,
        *,
        page: int,
        size: int,
        sort_col: str,
        sort_desc: bool,
        signal_filter: str,
        symbols: list[str] | None = None,
    ) -> dict[str, Any]:
        snapshot = await self.require_latest_snapshot()
        active_symbols = snapshot["active_symbols"]
        symbol_filter = set(symbols or [])
        if symbol_filter:
            active_symbols = [symbol for symbol in active_symbols if symbol in symbol_filter]
        scores = [
            score for score in snapshot["scores"]
            if not symbol_filter or score["symbol"] in symbol_filter
        ]
        histories = await self._read_histories(active_symbols)
        predictions: dict[str, dict[str, Any]] = {}
        if self.prediction_service:
            predictions = await self.prediction_service.get_latest_predictions_map(
                active_symbols,
                self.config.predict.bg_analyze_interval,
            )
        items = self._build_leaderboard_items(
            scores=scores,
            histories=histories,
            long_candidates=set(snapshot.get("long_candidates", [])),
            short_candidates=set(snapshot.get("short_candidates", [])),
            predictions=predictions,
        )
        if signal_filter != "all":
            items = [item for item in items if item["signal"] == signal_filter]

        sort_key = _resolve_sort_column(sort_col)
        if sort_key == "rank":
            sort_key = "score"
        items.sort(key=lambda item: item.get(sort_key, 0.0), reverse=sort_desc)
        for idx, item in enumerate(items, start=1):
            item["rank"] = idx

        start = max((page - 1) * size, 0)
        end = start + size
        freshness = await self._build_snapshot_freshness(snapshot["ts"])
        return {
            "total": len(items),
            "page": page,
            "size": size,
            "items": items[start:end],
            "generated_at": snapshot["ts"],
            "stale": freshness["is_stale"],
            "freshness": freshness,
            "requested_symbols": symbols or [],
        }

    async def _refresh_snapshot(
        self,
        *,
        task_id: str | None,
        task_type: str,
        source: str,
    ) -> dict[str, Any]:
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="build_universe",
            status="running",
            progress_current=1,
            progress_total=5,
            message="正在构建可交易合约池",
        )
        universe = await self._build_universe()
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="analyze_universe",
            status="running",
            progress_current=2,
            progress_total=5,
            message=f"开始分析交易池，共 {len(universe)} 个合约",
        )
        analysis_signals = await self._analyze_universe(universe)
        scores = self._rank_signals(analysis_signals)
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="write_histories",
            status="running",
            progress_current=3,
            progress_total=5,
            message=f"分析完成，写入评分历史，共 {len(scores)} 个有效结果",
        )
        await self._write_histories(scores)
        histories = await self._read_histories([score.symbol for score in scores])
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="build_regime",
            status="running",
            progress_current=4,
            progress_total=5,
            message="正在构建市场状态、做多/做空候选",
        )
        long_candidates = self._build_long_candidates(scores, histories)
        short_candidates = self._build_short_candidates(scores, histories)
        regime = self._build_market_regime(scores, histories)
        snapshot = {
            "ts": ensure_ts(),
            "trend_interval": self.config.rating.htf_interval,
            "entry_interval": self.config.rating.ltf_interval,
            "active_symbols": [score.symbol for score in scores],
            "all_symbol_count": len(scores),
            "scores": [score.to_dict() for score in scores],
            "long_candidates": long_candidates,
            "short_candidates": short_candidates,
            "market_regime": regime.to_dict(),
        }
        await self.store.append(self.config.storage.rating_snapshot_path, [snapshot])
        await self._log(
            task_id=task_id,
            task_type=task_type,
            source=source,
            phase="snapshot_persisted",
            status="running",
            progress_current=5,
            progress_total=5,
            message="最新评级快照已写入 JSONL",
            meta={
                "long_candidates": len(long_candidates),
                "short_candidates": len(short_candidates),
                "market_status": regime.status,
            },
        )
        return snapshot

    def _is_snapshot_stale(self, snapshot: dict[str, Any]) -> bool:
        fresh_after = utc_now() - timedelta(minutes=self.config.rating.auto_analyze_interval_mins)
        return parse_ts(snapshot["ts"]) < fresh_after

    async def _build_universe(self) -> list[tuple[str, float]]:
        exchange_info, tickers = await asyncio.gather(
            self.client.get_exchange_info(),
            self.client.get_ticker_24h(),
        )
        tradable = {
            item["symbol"]
            for item in exchange_info.get("symbols", [])
            if item.get("status") == "TRADING"
            and item.get("quoteAsset") == "USDT"
            and item.get("contractType") == "PERPETUAL"
        }
        ranked: list[tuple[str, float]] = []
        for ticker in tickers:
            symbol = ticker.get("symbol")
            if symbol not in tradable:
                continue
            quote_volume = float(ticker.get("quoteVolume", 0.0))
            if quote_volume < self.config.rating.min_quote_volume:
                continue
            ranked.append((symbol, quote_volume))
        ranked.sort(key=lambda item: item[1], reverse=True)
        return ranked[: self.config.rating.universe_size]

    async def _build_snapshot_freshness(self, latest_ts: str) -> dict[str, Any]:
        snapshots = await self.store.read(self.config.storage.rating_snapshot_path)
        sample = snapshots[-12:] if len(snapshots) > 12 else snapshots
        gaps: list[float] = []
        for previous, current in zip(sample, sample[1:]):
            previous_ts = parse_ts(previous["ts"])
            current_ts = parse_ts(current["ts"])
            gap_seconds = (current_ts - previous_ts).total_seconds()
            if gap_seconds > 0:
                gaps.append(gap_seconds)
        average_gap_seconds = mean(gaps) if gaps else float(self.config.rating.auto_analyze_interval_mins * 60)
        stale_threshold_seconds = max(average_gap_seconds * 2.0, 60.0)
        generated_at = parse_ts(latest_ts)
        lag_seconds = max((utc_now() - generated_at).total_seconds(), 0.0)
        return {
            "generated_at": latest_ts,
            "lag_seconds": round(lag_seconds, 3),
            "average_gap_seconds": round(average_gap_seconds, 3),
            "stale_threshold_seconds": round(stale_threshold_seconds, 3),
            "sample_size": len(gaps),
            "is_stale": lag_seconds > stale_threshold_seconds,
        }

    async def _analyze_universe(self, universe: list[tuple[str, float]]) -> list[AnalysisSignal]:
        semaphore = asyncio.Semaphore(self.config.rating.analysis_workers)

        async def _worker(symbol: str, quote_volume: float) -> AnalysisSignal | None:
            async with semaphore:
                try:
                    return await self._analyze_symbol(symbol, quote_volume)
                except Exception:
                    return None

        tasks = [asyncio.create_task(_worker(symbol, quote_volume)) for symbol, quote_volume in universe]
        results = await asyncio.gather(*tasks)
        return [result for result in results if result is not None]

    async def _analyze_symbol(self, symbol: str, quote_volume: float) -> AnalysisSignal | None:
        htf, ltf, funding, oi_points = await asyncio.gather(
            self.client.get_klines(symbol, self.config.rating.htf_interval, self.config.rating.kline_limit),
            self.client.get_klines(symbol, self.config.rating.ltf_interval, self.config.rating.kline_limit),
            self.client.get_funding_rate(symbol, limit=1),
            self.client.get_open_interest_history(symbol, period="1h", limit=25),
        )
        if len(htf) < 30 or len(ltf) < 30:
            return None
        htf_closes = [item.close for item in htf]
        ltf_closes = [item.close for item in ltf]
        htf_volumes = [item.volume for item in htf]
        ltf_volumes = [item.volume for item in ltf]
        return AnalysisSignal(
            symbol=symbol,
            realized_volatility=realized_volatility(htf_closes),
            atr_ratio=atr_ratio(htf),
            trend_strength=trend_strength(htf_closes),
            momentum_5=latest_momentum(htf_closes, periods=5),
            volume_zscore=volume_zscore(htf_volumes),
            oi_change_24h=oi_change_24h(oi_points),
            funding_rate_last=latest_funding_rate(funding),
            entry_atr_ratio=atr_ratio(ltf),
            entry_trend_strength=trend_strength(ltf_closes),
            entry_momentum_5=latest_momentum(ltf_closes, periods=5),
            entry_volume_zscore=volume_zscore(ltf_volumes),
            trend_interval=self.config.rating.htf_interval,
            entry_interval=self.config.rating.ltf_interval,
            quote_volume_24h=quote_volume,
            bollinger_snapshots={
                self.config.rating.ltf_interval: bollinger_snapshot(ltf_closes, period=20, std_multiplier=2.0)
            },
        )

    def _rank_signals(self, signals: list[AnalysisSignal]) -> list[CoinScore]:
        if not signals:
            return []

        volatility_raw = {
            signal.symbol: 0.4 * signal.atr_ratio + 0.6 * signal.entry_atr_ratio for signal in signals
        }
        trend_raw = {
            signal.symbol: (
                0.65 * abs(signal.trend_strength)
                + 0.20 * abs(signal.momentum_5)
                + 0.15 * abs(signal.entry_momentum_5)
            )
            for signal in signals
        }
        liquidity_raw = {signal.symbol: max(signal.quote_volume_24h, 1.0) for signal in signals}
        volume_raw = {
            signal.symbol: max(signal.volume_zscore, signal.entry_volume_zscore, 0.0) for signal in signals
        }
        oi_growth_raw = {signal.symbol: max(signal.oi_change_24h, 0.0) for signal in signals}
        negative_funding_raw = {
            signal.symbol: abs(min(signal.funding_rate_last, 0.0)) for signal in signals
        }
        positive_funding_raw = {
            signal.symbol: max(signal.funding_rate_last, 0.0) for signal in signals
        }

        volatility_scores = _normalize(volatility_raw, flat_value=0.5)
        trend_scores = _normalize(trend_raw, flat_value=0.5)
        liquidity_scores = _normalize(
            liquidity_raw,
            flat_value=0.5,
            transform=lambda value: 0.0 if value <= 0 else math.log10(value),
        )
        volume_scores = _normalize(volume_raw, flat_value=0.0)
        oi_growth_scores = _normalize(oi_growth_raw, flat_value=0.0)
        negative_funding_scores = _normalize(negative_funding_raw, flat_value=0.0)
        positive_funding_scores = _normalize(positive_funding_raw, flat_value=0.0)

        vol_weight, trend_weight, liquidity_weight = self.config.rating.normalized_weights
        ranked: list[CoinScore] = []
        for signal in signals:
            symbol = signal.symbol
            base_total = 100.0 * (
                vol_weight * volatility_scores[symbol]
                + trend_weight * trend_scores[symbol]
                + liquidity_weight * liquidity_scores[symbol]
            )
            squeeze_boost_score = 0.7 * oi_growth_scores[symbol] + 0.3 * negative_funding_scores[symbol]
            boost_points = 15.0 * squeeze_boost_score + 5.0 * volume_scores[symbol]
            penalty_points = 10.0 * positive_funding_scores[symbol]
            total_score_raw = base_total + boost_points - penalty_points
            score = clamp(total_score_raw, 0.0, 100.0)
            signal_strength_raw = clamp(
                50.0 + 400.0 * signal.trend_strength + 300.0 * signal.entry_momentum_5,
                0.0,
                100.0,
            )
            diagnostics = {
                "realized_volatility": signal.realized_volatility,
                "atr_ratio": signal.atr_ratio,
                "trend_strength": signal.trend_strength,
                "momentum_5": signal.momentum_5,
                "volume_zscore": signal.volume_zscore,
                "oi_change_24h": signal.oi_change_24h,
                "funding_rate_last": signal.funding_rate_last,
                "atr_htf_ratio": signal.atr_ratio,
                "trend_htf_strength": signal.trend_strength,
                "momentum_htf_5": signal.momentum_5,
                "volume_htf_zscore": signal.volume_zscore,
                "atr_ltf_ratio": signal.entry_atr_ratio,
                "trend_ltf_strength": signal.entry_trend_strength,
                "momentum_ltf_5": signal.entry_momentum_5,
                "volume_ltf_zscore": signal.entry_volume_zscore,
                "entry_atr_ratio": signal.entry_atr_ratio,
                "entry_trend_strength": signal.entry_trend_strength,
                "entry_momentum_5": signal.entry_momentum_5,
                "entry_volume_zscore": signal.entry_volume_zscore,
                "oi_growth_score": oi_growth_scores[symbol],
                "negative_funding_score": negative_funding_scores[symbol],
                "positive_funding_score": positive_funding_scores[symbol],
                "squeeze_boost_score": squeeze_boost_score,
                "boost_points": boost_points,
                "penalty_points": penalty_points,
                "volume_score": volume_scores[symbol],
                "base_score_raw": base_total,
                "total_score_raw": total_score_raw,
                "signal_strength_raw": signal_strength_raw,
                "quote_volume_24h": signal.quote_volume_24h,
                "trend_interval": signal.trend_interval,
                "entry_interval": signal.entry_interval,
                "bollinger_snapshots": signal.bollinger_snapshots,
            }
            ranked.append(
                CoinScore(
                    symbol=symbol,
                    score=score,
                    volatility_score=volatility_scores[symbol],
                    trend_score=trend_scores[symbol],
                    liquidity_score=liquidity_scores[symbol],
                    diagnostics=diagnostics,
                )
            )
        ranked.sort(key=lambda item: item.score, reverse=True)
        return ranked

    async def _write_histories(self, scores: list[CoinScore]) -> None:
        tasks = []
        ts = ensure_ts()
        for score in scores:
            path = self.config.storage.rating_history_dir / f"{score.symbol}.jsonl"
            row = {
                "ts": ts,
                "t": ts,
                "s": round(score.score, 4),
                "s_raw": round(score.diagnostics["total_score_raw"], 6),
                "sr": round(score.diagnostics["signal_strength_raw"], 6),
                "tr": round(score.diagnostics["entry_trend_strength"], 6),
                "m": round(score.diagnostics["entry_momentum_5"], 6),
                "a": round(score.diagnostics["entry_atr_ratio"], 6),
                "tr_h": round(score.diagnostics["trend_htf_strength"], 6),
                "m_h": round(score.diagnostics["momentum_htf_5"], 6),
                "a_h": round(score.diagnostics["atr_htf_ratio"], 6),
                "tr_l": round(score.diagnostics["trend_ltf_strength"], 6),
                "m_l": round(score.diagnostics["momentum_ltf_5"], 6),
                "a_l": round(score.diagnostics["atr_ltf_ratio"], 6),
                "v": round(score.diagnostics["volume_ltf_zscore"], 6),
                "oi": round(score.diagnostics["oi_change_24h"], 6),
                "fr": round(score.diagnostics["funding_rate_last"], 8),
                "tf_h": score.diagnostics["trend_interval"],
                "tf_l": score.diagnostics["entry_interval"],
                "bo": score.diagnostics.get("bollinger_snapshots", {}),
            }
            tasks.append(self.store.append(path, [row]))
        await asyncio.gather(*tasks)

    async def _read_histories(self, symbols: list[str]) -> dict[str, list[dict[str, Any]]]:
        tasks = {
            symbol: asyncio.create_task(self.store.read(self.config.storage.rating_history_dir / f"{symbol}.jsonl"))
            for symbol in symbols
        }
        histories: dict[str, list[dict[str, Any]]] = {}
        for symbol, task in tasks.items():
            histories[symbol] = await task
        return histories

    def _build_leaderboard_items(
        self,
        *,
        scores: list[dict[str, Any]],
        histories: dict[str, list[dict[str, Any]]],
        long_candidates: set[str],
        short_candidates: set[str],
        predictions: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        score_mean_periods = max(self.config.rating.score_mean_periods, 1)
        for raw_score in scores:
            symbol = raw_score["symbol"]
            diagnostics = raw_score["diagnostics"]
            history = histories.get(symbol, [])
            previous_score = history[-2]["s"] if len(history) >= 2 else raw_score["score"]
            score_values = [point["s"] for point in history[-score_mean_periods:]] or [raw_score["score"]]
            prediction = predictions.get(symbol, {})
            signal = "neutral"
            if symbol in long_candidates:
                signal = "long"
            elif symbol in short_candidates:
                signal = "short"
            items.append(
                {
                    "rank": 0,
                    "symbol": symbol,
                    "score": round(raw_score["score"], 2),
                    "score_growth": round(raw_score["score"] - previous_score, 2),
                    "score_mean": round(mean(score_values), 2),
                    "signal_strength": round(diagnostics["signal_strength_raw"], 2),
                    "trend_htf": round(diagnostics["trend_htf_strength"], 6),
                    "trend_ltf": round(diagnostics["trend_ltf_strength"], 6),
                    "predict_surge": round(prediction.get("surge_prob", 0.0), 2),
                    "predict_crash": round(prediction.get("crash_prob", 0.0), 2),
                    "volatility": round(raw_score["volatility_score"], 6),
                    "liquidity": round(raw_score["liquidity_score"], 6),
                    "oi_growth": round(diagnostics["oi_change_24h"] * 100.0, 2),
                    "signal": signal,
                    "score_history": [round(point["s"], 2) for point in history[-12:]] or [round(raw_score["score"], 2)],
                    "score_history_ts": [point["ts"] for point in history[-12:]],
                }
            )
        return items

    def _build_long_candidates(
        self,
        scores: list[CoinScore],
        histories: dict[str, list[dict[str, Any]]],
    ) -> list[str]:
        ranked = []
        for score in scores:
            diagnostics = score.diagnostics
            if diagnostics["trend_htf_strength"] <= 0:
                continue
            if (
                diagnostics["trend_ltf_strength"] < self.config.rating.trade_long_entry_min_trend
                and diagnostics["momentum_ltf_5"] < self.config.rating.trade_long_entry_min_momentum
            ):
                continue
            if score.score < self.config.rating.trade_candidate_score_floor:
                continue
            history = histories.get(score.symbol, [])
            motion = max(
                _continuous_motion([point["s"] for point in history[-self.config.rating.trade_trend_motion_lookback_points :]], "long"),
                _continuous_motion([point["sr"] for point in history[-self.config.rating.trade_trend_motion_lookback_points :]], "long"),
            )
            recent_delta = _recent_delta([point["s"] for point in history])
            if recent_delta <= -self.config.rating.trade_long_pullback_guard_points:
                continue
            if motion < self.config.rating.trade_min_continuous_trend_motion:
                continue
            trend_score_htf = score_to_centered_100(diagnostics["trend_htf_strength"], scale=0.05)
            trend_score_ltf = score_to_centered_100(diagnostics["trend_ltf_strength"], scale=0.05)
            momentum_score_ltf = score_to_centered_100(diagnostics["momentum_ltf_5"], scale=0.05)
            atr_ltf = max(diagnostics["atr_ltf_ratio"], 1e-6)
            spike_ratio = max(diagnostics["momentum_ltf_5"], 0.0) / atr_ltf
            extension = max(0.0, spike_ratio - self.config.rating.trade_spike_atr_multiplier)
            spike_penalty = 20.0 * extension
            behavior_rank = (
                0.38 * score.score
                + 0.32 * trend_score_htf
                + 0.15 * trend_score_ltf
                + 0.15 * momentum_score_ltf
                - spike_penalty
            )
            ranked.append((behavior_rank, score.symbol))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in ranked[: self.config.rating.top_n]]

    def _build_short_candidates(
        self,
        scores: list[CoinScore],
        histories: dict[str, list[dict[str, Any]]],
    ) -> list[str]:
        ranked = []
        for score in scores:
            diagnostics = score.diagnostics
            if diagnostics["trend_htf_strength"] >= 0:
                continue
            if (
                diagnostics["trend_ltf_strength"] > -self.config.rating.trade_long_entry_min_trend
                and diagnostics["momentum_ltf_5"] > -self.config.rating.trade_long_entry_min_momentum
            ):
                continue
            if score.score < self.config.rating.trade_candidate_score_floor:
                continue
            history = histories.get(score.symbol, [])
            motion = max(
                _continuous_motion([point["s"] for point in history[-self.config.rating.trade_trend_motion_lookback_points :]], "short"),
                _continuous_motion([point["sr"] for point in history[-self.config.rating.trade_trend_motion_lookback_points :]], "short"),
            )
            recent_delta = _recent_delta([point["s"] for point in history])
            if recent_delta >= self.config.rating.trade_long_pullback_guard_points:
                continue
            if motion < self.config.rating.trade_min_continuous_trend_motion:
                continue
            trend_score_htf = score_to_centered_100(-diagnostics["trend_htf_strength"], scale=0.05)
            trend_score_ltf = score_to_centered_100(-diagnostics["trend_ltf_strength"], scale=0.05)
            momentum_score_ltf = score_to_centered_100(-diagnostics["momentum_ltf_5"], scale=0.05)
            atr_ltf = max(diagnostics["atr_ltf_ratio"], 1e-6)
            spike_ratio = abs(min(diagnostics["momentum_ltf_5"], 0.0)) / atr_ltf
            extension = max(0.0, spike_ratio - self.config.rating.trade_spike_atr_multiplier)
            spike_penalty = 20.0 * extension
            behavior_rank = (
                0.38 * score.score
                + 0.32 * trend_score_htf
                + 0.15 * trend_score_ltf
                + 0.15 * momentum_score_ltf
                - spike_penalty
            )
            ranked.append((behavior_rank, score.symbol))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in ranked[: self.config.rating.top_n]]

    def _build_market_regime(
        self,
        scores: list[CoinScore],
        histories: dict[str, list[dict[str, Any]]],
    ) -> MarketRegime:
        bullish = 0
        bearish = 0
        conflict = 0
        score_values: list[float] = []
        trend_values: list[float] = []
        momentum_values: list[float] = []
        atr_values: list[float] = []
        rising = 0
        falling = 0
        short_squeeze_risk = 0
        long_bull_trap_risk = 0
        for score in scores:
            score_values.append(score.score)
            trend = score.diagnostics["trend_strength"]
            momentum = score.diagnostics["momentum_5"]
            atr = score.diagnostics["atr_ratio"]
            trend_values.append(trend)
            momentum_values.append(momentum)
            atr_values.append(atr)
            if trend > 0 and momentum > 0:
                bullish += 1
            elif trend < 0 and momentum < 0:
                bearish += 1
            else:
                conflict += 1
            history = histories.get(score.symbol, [])
            if len(history) >= 2:
                delta = history[-1]["s"] - history[-2]["s"]
                if delta >= 1.0:
                    rising += 1
                elif delta <= -1.0:
                    falling += 1
                if trend < 0 and delta >= 2.0:
                    short_squeeze_risk += 1
                if trend > 0 and delta <= -2.0:
                    long_bull_trap_risk += 1
        total = max(len(scores), 1)
        bullish_ratio = bullish / total
        bearish_ratio = bearish / total
        conflict_ratio = conflict / total
        breadth_index = bullish_ratio - bearish_ratio
        score_bias = clamp((mean(score_values) - 50.0) / 50.0, -1.0, 1.0)
        trend_bias = clamp(mean(trend_values) / 0.03, -1.0, 1.0)
        momentum_bias = clamp(mean(momentum_values) / 0.03, -1.0, 1.0)
        strength_index = clamp(
            0.50 * breadth_index + 0.25 * score_bias + 0.15 * trend_bias + 0.10 * momentum_bias,
            -1.0,
            1.0,
        )
        directional_confidence = clamp(
            abs(strength_index) * (1.0 - min(1.0, conflict_ratio * 0.75)),
            0.0,
            1.0,
        )
        volatility_regime = _volatility_regime(median_value(atr_values))
        if volatility_regime in {"high", "extreme"}:
            directional_confidence = clamp(directional_confidence - 0.08, 0.0, 1.0)
        if directional_confidence < 0.20 or abs(strength_index) < 0.08:
            phase = "sideways"
        elif strength_index >= 0.20:
            phase = "bullish"
        elif strength_index <= -0.20:
            phase = "bearish"
        else:
            phase = "mixed"

        if phase == "bullish" and directional_confidence >= 0.35:
            recommendation = "long"
            status_label = "多头阶段 (Bullish)"
            description = "市场广度与趋势同步偏多，适合优先寻找多头标的。"
        elif phase == "bearish" and directional_confidence >= 0.35:
            recommendation = "short"
            status_label = "空头阶段 (Bearish)"
            description = "市场广度与趋势同步偏空，适合优先寻找空头标的。"
        else:
            recommendation = "wait"
            status_label = "震荡阶段 (Neutral)"
            description = "方向一致性不足，优先等待明确的突破或回踩。"
        summary = (
            f"phase={phase}, confidence={directional_confidence:.2f}, "
            f"breadth={breadth_index:.2f}, vol={volatility_regime}"
        )
        return MarketRegime(
            status=phase if phase != "sideways" else "neutral",
            status_label=status_label,
            confidence=directional_confidence,
            strength_index=strength_index,
            breadth_index=breadth_index,
            volatility_regime=volatility_regime,
            trade_recommendation=recommendation,
            recommendation_desc=description,
            summary=summary,
            diagnostics={
                "bullish_ratio": bullish_ratio,
                "bearish_ratio": bearish_ratio,
                "conflict_ratio": conflict_ratio,
                "score_mean": mean(score_values),
                "score_rising_ratio": rising / total,
                "score_falling_ratio": falling / total,
                "short_squeeze_risk_ratio": short_squeeze_risk / total,
                "long_bull_trap_risk_ratio": long_bull_trap_risk / total,
            },
        )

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


def _normalize(
    raw_values: dict[str, float],
    *,
    flat_value: float,
    transform: Any | None = None,
) -> dict[str, float]:
    transformed = {
        key: transform(value) if transform is not None else value for key, value in raw_values.items()
    }
    values = list(transformed.values())
    if not values:
        return {}
    low = min(values)
    high = max(values)
    if high == low:
        return {key: flat_value for key in transformed}
    return {key: (value - low) / (high - low) for key, value in transformed.items()}


def _continuous_motion(values: list[float], direction: str) -> float:
    if len(values) < 2:
        return 0.0
    motion = 0.0
    for idx in range(len(values) - 1, 0, -1):
        delta = values[idx] - values[idx - 1]
        if direction == "long":
            if delta <= 0:
                break
            motion += delta
        else:
            if delta >= 0:
                break
            motion += abs(delta)
    return motion


def _recent_delta(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    return values[-1] - values[-2]


def _volatility_regime(median_atr_ratio: float) -> str:
    if median_atr_ratio >= 0.06:
        return "extreme"
    if median_atr_ratio >= 0.04:
        return "high"
    if median_atr_ratio >= 0.025:
        return "elevated"
    if median_atr_ratio <= 0.012:
        return "very_low"
    if median_atr_ratio <= 0.018:
        return "low"
    return "normal"


def _resolve_sort_column(sort_col: str) -> str:
    aliases = {
        "trend": "trend_htf",
        "trend_htf": "trend_htf",
        "trend_ltf": "trend_ltf",
        "score": "score",
        "score_growth": "score_growth",
        "score_mean": "score_mean",
        "signal_strength": "signal_strength",
        "predict_surge": "predict_surge",
        "predict_crash": "predict_crash",
        "vol": "volatility",
        "volatility": "volatility",
        "liquid": "liquidity",
        "liquidity": "liquidity",
        "oi_growth": "oi_growth",
        "rank": "rank",
    }
    return aliases.get(sort_col, "score")
