from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from binance_perpetual_rating_service.analytics.prediction_service import PredictionService
from binance_perpetual_rating_service.config import AppConfig
from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore, ensure_ts, utc_now


class PredictionArtifactCleanupTest(unittest.IsolatedAsyncioTestCase):
    async def test_cleanup_removes_legacy_profiles_and_invalid_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            config = AppConfig()
            config.storage.data_root = Path(tmpdir)
            config.ensure_directories()
            store = JsonlStore(3)
            service = PredictionService(config, store, client=None)  # type: ignore[arg-type]

            legacy_dir = config.storage.prediction_model_dir / "BTCUSDT" / "15m" / "profile_legacy"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (legacy_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "symbol": "BTCUSDT",
                        "interval": "15m",
                        "trained_at": ensure_ts(),
                        "train_data_end_time": ensure_ts(),
                        "config_hash": "legacy",
                        "surge_threshold_pct": 2.0,
                        "crash_threshold_pct": -2.0,
                    }
                ),
                encoding="utf-8",
            )
            (legacy_dir / "scaler.json").write_text("{}", encoding="utf-8")
            (legacy_dir / "crash_model.json").write_text("{}", encoding="utf-8")
            (legacy_dir / "surge_model.json").write_text("{}", encoding="utf-8")

            valid_hash = config.predict.config_hash("ETHUSDT", "15m")
            valid_dir = config.storage.prediction_model_dir / "ETHUSDT" / "15m" / f"profile_{valid_hash}"
            valid_dir.mkdir(parents=True, exist_ok=True)
            manifest = {
                "symbol": "ETHUSDT",
                "interval": "15m",
                "model_type": "lightgbm",
                "trained_at": ensure_ts(),
                "train_data_end_time": ensure_ts(),
                "profile_valid_until": ensure_ts(utc_now() + timedelta(minutes=600)),
                "config_hash": valid_hash,
                "surge_threshold_pct": 2.0,
                "crash_threshold_pct": -2.0,
            }
            (valid_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            for filename in ("scaler.pkl", "crash_model.pkl", "surge_model.pkl"):
                (valid_dir / filename).write_bytes(b"ok")
            (valid_dir / "scaler.json").write_text("{}", encoding="utf-8")

            history_path = config.storage.prediction_history_dir / "BTCUSDT__15m.jsonl"
            await store.append(
                history_path,
                [
                    {
                        "ts": ensure_ts(),
                        "symbol": "BTCUSDT",
                        "interval": "15m",
                        "surge_prob": 10.0,
                        "crash_prob": 20.0,
                        "risk_level": "NEUTRAL",
                        "rsi": 50.0,
                        "vol_breakout": 1.0,
                        "hist_confidence": 12,
                        "source": "rule_fallback",
                        "model_profile": config.predict.config_hash("BTCUSDT", "15m"),
                        "status": "ok",
                        "error": None,
                        "diagnostics": {},
                    },
                    {
                        "ts": ensure_ts(),
                        "symbol": "BTCUSDT",
                        "interval": "15m",
                        "surge_prob": 11.0,
                        "crash_prob": 19.0,
                        "risk_level": "NEUTRAL",
                        "rsi": 49.0,
                        "vol_breakout": 0.9,
                        "hist_confidence": 15,
                        "source": "model",
                        "model_profile": config.predict.config_hash("BTCUSDT", "15m"),
                        "status": "ok",
                        "error": None,
                        "generated_at": ensure_ts(),
                        "feature_open_time": ensure_ts(),
                        "feature_close_time": ensure_ts(),
                        "profile_valid_until": ensure_ts(utc_now() + timedelta(minutes=600)),
                        "diagnostics": {},
                    },
                ],
            )

            stats = await service.cleanup_legacy_artifacts()

            self.assertGreaterEqual(stats["removed_profiles"], 1)
            self.assertEqual(stats["touched_history_files"], 1)
            self.assertEqual(stats["removed_history_records"], 1)
            self.assertFalse(legacy_dir.exists())
            self.assertTrue(valid_dir.exists())
            self.assertFalse((valid_dir / "scaler.json").exists())

            remaining = await store.read(history_path)
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["generated_at"] is not None, True)


if __name__ == "__main__":
    unittest.main()
