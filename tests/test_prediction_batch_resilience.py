from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from urllib.error import URLError

from binance_perpetual_rating_service.analytics.prediction_service import PredictionService
from binance_perpetual_rating_service.clients.binance import BinanceFuturesClient
from binance_perpetual_rating_service.config import AppConfig
from binance_perpetual_rating_service.domain import PredictionResult
from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore, ensure_ts, utc_now


class FakePredictionService(PredictionService):
    def __init__(self) -> None:
        super().__init__(AppConfig(), JsonlStore(3), client=None)  # type: ignore[arg-type]

    async def predict_one(self, symbol: str, interval: str, **_: object) -> PredictionResult:
        if symbol in {"FAILUSDT", "STALEUSDT"}:
            raise RuntimeError("handshake timed out")
        return PredictionResult(
            symbol=symbol,
            interval=interval,
            surge_prob=55.0,
            crash_prob=10.0,
            risk_level="SURGE",
            rsi=60.0,
            vol_breakout=1.2,
            hist_confidence=42,
            source="model",
            model_profile="test",
        )


class PredictionBatchResilienceTest(unittest.IsolatedAsyncioTestCase):
    async def test_batch_returns_error_item_instead_of_raising(self) -> None:
        service = FakePredictionService()
        results = await service.predict_batch(["FAILUSDT", "BTCUSDT"], ["15m"])
        by_symbol = {item.symbol: item for item in results}
        self.assertEqual(by_symbol["BTCUSDT"].status, "ok")
        self.assertEqual(by_symbol["FAILUSDT"].status, "error")
        self.assertIn("handshake timed out", by_symbol["FAILUSDT"].error or "")

    async def test_batch_returns_error_when_prediction_fails(self) -> None:
        service = FakePredictionService()
        results = await service.predict_batch(["STALEUSDT"], ["15m"])
        self.assertEqual(results[0].status, "error")
        self.assertIn("handshake timed out", results[0].error or "")

    async def test_stale_cache_is_ignored_when_profile_mismatches_active_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            config = AppConfig()
            config.storage.data_root = config.storage.data_root.__class__(tmpdir)
            config.ensure_directories()
            store = JsonlStore(3)
            service = PredictionService(config, store, client=None)  # type: ignore[arg-type]
            await store.append(
                config.storage.prediction_history_dir / "BTCUSDT__15m.jsonl",
                [
                    {
                        "ts": ensure_ts(),
                        "symbol": "BTCUSDT",
                        "interval": "15m",
                        "surge_prob": 15.0,
                        "crash_prob": 70.0,
                        "risk_level": "EXTREME",
                        "rsi": 40.0,
                        "vol_breakout": 1.1,
                        "hist_confidence": 23,
                        "source": "model",
                        "model_profile": "profile_from_wrong_threshold",
                        "status": "ok",
                        "error": None,
                        "diagnostics": {},
                    }
                ],
            )
            cached = await service._load_latest_prediction_result("BTCUSDT", "15m")
            self.assertIsNone(cached)

    async def test_manifest_expiry_uses_training_data_end_time(self) -> None:
        service = FakePredictionService()
        manifest = {
            "interval_minutes": 15,
            "max_age_bars": 40,
            "trained_at": utc_now().isoformat(),
            "train_data_end_time": (utc_now() - timedelta(minutes=15 * 41)).isoformat(),
        }
        self.assertTrue(service._manifest_expired(manifest))


class BinanceRetryClassifierTest(unittest.TestCase):
    def test_retryable_ssl_timeout_is_detected(self) -> None:
        error = URLError("The handshake operation timed out")
        self.assertTrue(BinanceFuturesClient._is_retryable_network_error(error))


if __name__ == "__main__":
    unittest.main()
