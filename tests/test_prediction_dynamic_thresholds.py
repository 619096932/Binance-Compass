from __future__ import annotations

import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from binance_perpetual_rating_service.analytics.prediction_service import PredictionService
from binance_perpetual_rating_service.config import AppConfig
from binance_perpetual_rating_service.domain import Candle
from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore


def _make_candle(
    open_time: datetime,
    close: float,
    *,
    high: float | None = None,
    low: float | None = None,
    volume: float = 1000.0,
    quote_volume: float = 5_000_000.0,
) -> Candle:
    return Candle(
        open_time=open_time,
        open=close,
        high=high if high is not None else close,
        low=low if low is not None else close,
        close=close,
        volume=volume,
        quote_volume=quote_volume,
    )


class PredictionDynamicThresholdsTest(unittest.TestCase):
    def _service(self) -> PredictionService:
        with tempfile.TemporaryDirectory() as tmpdir:
            config = AppConfig()
            config.storage.data_root = Path(tmpdir)
            config.ensure_directories()
            store = JsonlStore(3)
            return PredictionService(config, store, client=None)  # type: ignore[arg-type]

    def test_dataset_uses_future_window_extremes_instead_of_terminal_close(self) -> None:
        service = self._service()
        service.config.predict.look_ahead_bars = 2
        service.config.predict.dynamic_threshold_enabled = False

        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        candles = [
            _make_candle(start + timedelta(minutes=15 * idx), 100.0, high=100.2, low=99.8)
            for idx in range(61)
        ]
        candles.append(_make_candle(start + timedelta(minutes=15 * 61), 100.4, high=102.6, low=100.1))
        candles.append(_make_candle(start + timedelta(minutes=15 * 62), 100.8, high=101.1, low=100.5))

        dataset = service._build_dataset(candles, "15m")

        self.assertEqual(len(dataset), 1)
        self.assertEqual(dataset[0]["surge_label"], 1)
        self.assertGreater(dataset[0]["future_max_return_pct"], 2.0)
        self.assertGreater(dataset[0]["future_min_return_pct"], -2.0)

    def test_latest_feature_contains_dynamic_threshold_context(self) -> None:
        service = self._service()

        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        candles: list[Candle] = []
        for idx in range(70):
            close = 100.0 + idx * 0.18 + math.sin(idx / 5.0) * 0.35
            candles.append(
                _make_candle(
                    start + timedelta(minutes=15 * idx),
                    close,
                    high=close + 0.45,
                    low=close - 0.4,
                    quote_volume=60_000_000.0,
                )
            )

        latest = service._extract_latest_feature(candles, "15m")

        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual(latest["label_mode"], service.config.predict.label_mode)
        self.assertEqual(latest["liquidity_bucket"], "A")
        self.assertGreaterEqual(latest["surge_trigger_pct"], service.config.predict.surge_threshold_pct)
        self.assertLessEqual(latest["crash_trigger_pct"], service.config.predict.crash_threshold_pct)
        self.assertGreater(latest["estimated_daily_quote_volume"], service.config.predict.liquidity_bucket_high_quote_volume_24h)

    def test_price_guidance_returns_trigger_and_targets(self) -> None:
        service = self._service()
        service.config.predict.look_ahead_bars = 3

        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        pattern = [0.0, 0.25, 0.6, 0.92, 0.72, 0.95, 1.22, 1.38]
        candles: list[Candle] = []
        for idx in range(96):
            base = 100.0 + (idx // len(pattern)) * 0.12
            close = base + pattern[idx % len(pattern)]
            extra_high = 0.65 if idx % len(pattern) in {2, 3, 6, 7} else 0.28
            extra_low = 0.35 if idx % len(pattern) in {0, 1, 4, 5} else 0.18
            candles.append(
                _make_candle(
                    start + timedelta(minutes=15 * idx),
                    close,
                    high=close + extra_high,
                    low=close - extra_low,
                    quote_volume=18_000_000.0,
                )
            )

        latest = service._extract_latest_feature(candles, "15m")
        assert latest is not None
        guidance = service._build_price_guidance(candles, "15m", latest)

        self.assertIn("surge_trigger_price", guidance)
        self.assertIn("crash_trigger_price", guidance)
        self.assertGreaterEqual(guidance["guidance_samples"], 3)
        self.assertEqual(guidance["guidance_source"], "historical_projection")
        self.assertIsNotNone(guidance.get("target_price_base"))
        self.assertIsNotNone(guidance.get("target_price_stretch"))
        self.assertIsNotNone(guidance.get("invalidation_price_base"))
        self.assertIsNotNone(guidance.get("invalidation_price_stretch"))

    def test_price_guidance_falls_back_to_projection_levels_when_matches_are_sparse(self) -> None:
        service = self._service()
        service.config.predict.look_ahead_bars = 3

        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        candles: list[Candle] = []
        for idx in range(70):
            close = 100.0 + idx * 0.03
            if idx >= 66:
                close += (idx - 65) * 1.4
            candles.append(
                _make_candle(
                    start + timedelta(minutes=15 * idx),
                    close,
                    high=close + (0.9 if idx >= 66 else 0.2),
                    low=close - (0.45 if idx >= 66 else 0.15),
                    quote_volume=2_000_000.0,
                )
            )

        latest = service._extract_latest_feature(candles, "15m")
        assert latest is not None
        guidance = service._build_price_guidance(candles, "15m", latest)

        self.assertLess(guidance["guidance_samples"], 2)
        self.assertEqual(guidance["guidance_source"], "threshold_fallback")
        self.assertIsNotNone(guidance.get("target_price_base"))
        self.assertIsNotNone(guidance.get("target_price_stretch"))
        self.assertIsNotNone(guidance.get("invalidation_price_base"))
        self.assertIsNotNone(guidance.get("invalidation_price_stretch"))

    def test_prediction_result_exposes_valid_long_trade_plan(self) -> None:
        service = self._service()
        guidance = {
            "guidance_samples": 9,
            "guidance_source": "historical_projection",
            "surge_trigger_price": 101.0,
            "crash_trigger_price": 98.6,
            "long_target_price_base": 103.6,
            "long_target_price_stretch": 105.1,
            "long_invalidation_price_base": 99.5,
            "long_invalidation_price_stretch": 98.7,
            "short_target_price_base": 97.1,
            "short_target_price_stretch": 95.8,
            "short_invalidation_price_base": 101.4,
            "short_invalidation_price_stretch": 102.4,
        }
        features = {
            "rsi": 61.0,
            "vol_breakout": 1.18,
            "label_mode": service.config.predict.label_mode,
            "liquidity_bucket": "A",
            "volatility_ref": 0.011,
            "surge_trigger_pct": 1.0,
            "crash_trigger_pct": -1.4,
        }

        result = service._build_prediction_result(
            symbol="BTCUSDT",
            interval="15m",
            surge_prob=63.0,
            crash_prob=24.0,
            source="model",
            model_profile="test-profile",
            features=features,
            hist_confidence=7,
            guidance=guidance,
        )

        self.assertEqual(result.guidance_source, "historical_projection")
        self.assertEqual(result.guidance_confidence, "high")
        self.assertEqual(result.trade_bias, "long")
        self.assertTrue(result.trade_setup_valid)
        self.assertEqual(result.entry_trigger_price, 101.0)
        self.assertEqual(result.take_profit_price_base, 103.6)
        self.assertEqual(result.stop_loss_price_base, 99.5)
        self.assertGreater(result.risk_reward_base or 0.0, 1.2)
        self.assertIn("做多可交易", result.trade_summary or "")

    def test_prediction_result_exposes_valid_short_trade_plan(self) -> None:
        service = self._service()
        guidance = {
            "guidance_samples": 6,
            "guidance_source": "historical_projection",
            "surge_trigger_price": 101.5,
            "crash_trigger_price": 98.2,
            "long_target_price_base": 103.4,
            "long_target_price_stretch": 104.9,
            "long_invalidation_price_base": 99.1,
            "long_invalidation_price_stretch": 98.2,
            "short_target_price_base": 96.0,
            "short_target_price_stretch": 94.4,
            "short_invalidation_price_base": 99.8,
            "short_invalidation_price_stretch": 101.1,
        }
        features = {
            "rsi": 39.0,
            "vol_breakout": 1.24,
            "label_mode": service.config.predict.label_mode,
            "liquidity_bucket": "B",
            "volatility_ref": 0.013,
            "surge_trigger_pct": 1.5,
            "crash_trigger_pct": -1.8,
        }

        result = service._build_prediction_result(
            symbol="SOLUSDT",
            interval="15m",
            surge_prob=21.0,
            crash_prob=58.0,
            source="model",
            model_profile="test-profile",
            features=features,
            hist_confidence=5,
            guidance=guidance,
        )

        self.assertEqual(result.guidance_confidence, "medium")
        self.assertEqual(result.trade_bias, "short")
        self.assertTrue(result.trade_setup_valid)
        self.assertEqual(result.entry_trigger_price, 98.2)
        self.assertEqual(result.take_profit_price_base, 96.0)
        self.assertEqual(result.stop_loss_price_base, 99.8)
        self.assertGreater(result.risk_reward_base or 0.0, 1.2)
        self.assertIn("做空可交易", result.trade_summary or "")

    def test_prediction_result_marks_neutral_setups_as_observe_only(self) -> None:
        service = self._service()
        guidance = {
            "guidance_samples": 1,
            "guidance_source": "threshold_fallback",
            "surge_trigger_price": 101.0,
            "crash_trigger_price": 99.0,
        }
        features = {
            "rsi": 50.0,
            "vol_breakout": 1.0,
            "label_mode": service.config.predict.label_mode,
            "liquidity_bucket": "C",
            "volatility_ref": 0.01,
            "surge_trigger_pct": 1.0,
            "crash_trigger_pct": -1.0,
        }

        result = service._build_prediction_result(
            symbol="ETHUSDT",
            interval="15m",
            surge_prob=34.0,
            crash_prob=32.0,
            source="model",
            model_profile="test-profile",
            features=features,
            hist_confidence=2,
            guidance=guidance,
        )

        self.assertEqual(result.trade_bias, "neutral")
        self.assertFalse(result.trade_setup_valid)
        self.assertIsNone(result.entry_trigger_price)
        self.assertIn("观望", result.trade_summary or "")


if __name__ == "__main__":
    unittest.main()
