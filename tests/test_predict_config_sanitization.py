from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from binance_perpetual_rating_service.config import load_app_config


class PredictConfigSanitizationTest(unittest.TestCase):
    def test_load_app_config_normalizes_threshold_signs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            config_dir = root / "data" / "config"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_path = config_dir / "system_config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "predict": {
                            "look_ahead_bars": 0,
                            "surge_threshold_pct": -4.0,
                            "crash_threshold_pct": 3.0,
                            "bg_analyze_interval": "15m",
                            "volatility_window": 2,
                            "liquidity_bucket_high_quote_volume_24h": 10_000_000,
                            "liquidity_bucket_mid_quote_volume_24h": 50_000_000,
                            "high_liquidity_threshold_multiplier": -1.0,
                            "mid_liquidity_threshold_multiplier": 0.0,
                            "low_liquidity_threshold_multiplier": -3.0,
                        }
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            previous_cwd = Path.cwd()
            try:
                os.chdir(root)
                config = load_app_config()
            finally:
                os.chdir(previous_cwd)

            self.assertEqual(config.predict.look_ahead_bars, 1)
            self.assertEqual(config.predict.surge_threshold_pct, 4.0)
            self.assertEqual(config.predict.crash_threshold_pct, -3.0)
            self.assertEqual(config.predict.volatility_window, 5)
            self.assertGreater(
                config.predict.liquidity_bucket_high_quote_volume_24h,
                config.predict.liquidity_bucket_mid_quote_volume_24h,
            )
            self.assertEqual(config.predict.high_liquidity_threshold_multiplier, 1.8)
            self.assertEqual(config.predict.mid_liquidity_threshold_multiplier, 1.6)
            self.assertEqual(config.predict.low_liquidity_threshold_multiplier, 1.4)
            persisted = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["predict"]["look_ahead_bars"], 1)
            self.assertEqual(persisted["predict"]["surge_threshold_pct"], 4.0)
            self.assertEqual(persisted["predict"]["crash_threshold_pct"], -3.0)
            self.assertEqual(persisted["predict"]["volatility_window"], 5)
            self.assertEqual(persisted["predict"]["high_liquidity_threshold_multiplier"], 1.8)
            self.assertEqual(persisted["predict"]["mid_liquidity_threshold_multiplier"], 1.6)
            self.assertEqual(persisted["predict"]["low_liquidity_threshold_multiplier"], 1.4)


if __name__ == "__main__":
    unittest.main()
