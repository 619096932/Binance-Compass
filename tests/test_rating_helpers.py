from __future__ import annotations

import unittest

from binance_perpetual_rating_service.analytics.rating_service import _continuous_motion, _normalize, _recent_delta


class RatingHelperTest(unittest.TestCase):
    def test_continuous_motion_long(self) -> None:
        self.assertEqual(_continuous_motion([10.0, 12.0, 15.0, 14.0], "long"), 0.0)
        self.assertEqual(_continuous_motion([10.0, 12.0, 15.0], "long"), 5.0)

    def test_recent_delta(self) -> None:
        self.assertEqual(_recent_delta([10.0, 12.5]), 2.5)

    def test_normalize_flat_values(self) -> None:
        normalized = _normalize({"a": 1.0, "b": 1.0}, flat_value=0.5)
        self.assertEqual(normalized, {"a": 0.5, "b": 0.5})


if __name__ == "__main__":
    unittest.main()

