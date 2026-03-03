from __future__ import annotations

import unittest

from binance_perpetual_risk_monitor.monitor import _smooth_score, _stabilize_risk_level


class RiskMonitorSmoothingTest(unittest.TestCase):
    def test_smooth_score_applies_deadband(self) -> None:
        value = _smooth_score(
            previous_score=20.0,
            raw_score=21.2,
            rise_alpha=0.32,
            decay_alpha=0.14,
            deadband=2.5,
            max_step_up=8.0,
            max_step_down=5.0,
        )
        self.assertEqual(value, 20.0)

    def test_smooth_score_limits_single_step_jump(self) -> None:
        value = _smooth_score(
            previous_score=10.0,
            raw_score=70.0,
            rise_alpha=0.5,
            decay_alpha=0.2,
            deadband=0.0,
            max_step_up=8.0,
            max_step_down=5.0,
        )
        self.assertEqual(value, 18.0)

    def test_risk_level_hysteresis_holds_previous_band(self) -> None:
        level = _stabilize_risk_level(
            score=46.5,
            previous_level="HIGH",
            high_threshold=50.0,
            critical_threshold=75.0,
            hysteresis_margin=6.0,
        )
        self.assertEqual(level, "HIGH")


if __name__ == "__main__":
    unittest.main()
