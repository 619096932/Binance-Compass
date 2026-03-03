from __future__ import annotations

import unittest

from binance_perpetual_risk_monitor.telemetry import SymbolTelemetry


class RiskTelemetryTest(unittest.TestCase):
    def test_volume_spike_ratio_stays_neutral_without_history_baseline(self) -> None:
        telemetry = SymbolTelemetry()
        telemetry.record_trade("2026-03-03T12:00:00+00:00", 1.0, 100.0, buyer_is_maker=False)
        telemetry.record_trade("2026-03-03T12:00:05+00:00", 1.1, 120.0, buyer_is_maker=True)

        snapshot = telemetry.snapshot("2026-03-03T12:00:08+00:00")

        self.assertEqual(snapshot["volume_spike_ratio_10s"], 1.0)
        self.assertGreaterEqual(snapshot["aggressive_buy_share_10s"], 0.0)
        self.assertGreaterEqual(snapshot["aggressive_sell_share_10s"], 0.0)


if __name__ == "__main__":
    unittest.main()
