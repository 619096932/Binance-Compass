from __future__ import annotations

import unittest

from binance_perpetual_risk_monitor.clients.analysis_client import AnalysisClient
from binance_perpetual_risk_monitor.config import AnalysisSettings


class FakeAnalysisClient(AnalysisClient):
    def __init__(
        self,
        settings: AnalysisSettings,
        *,
        leaderboard_payload=None,
        predict_payload=None,
    ) -> None:
        super().__init__(settings)
        self._leaderboard_payload = leaderboard_payload
        self._predict_payload = predict_payload

    async def _get(self, path: str, *, params=None):
        if path == "/rating/regime":
            return {
                "code": 200,
                "msg": "success",
                "data": {
                    "status": "bullish",
                    "trade_recommendation": "long",
                    "confidence": 0.82,
                },
            }
        if path == "/rating/leaderboard":
            if self._leaderboard_payload is not None:
                return self._leaderboard_payload
            return {
                "code": 200,
                "msg": "success",
                "data": {
                    "stale": False,
                    "generated_at": "2026-03-03T12:00:00+00:00",
                    "items": [
                        {
                            "symbol": "BTCUSDT",
                            "score": 91.5,
                            "score_growth": 4.2,
                            "score_mean": 83.0,
                            "signal": "long",
                            "signal_strength": 77.2,
                            "trend_htf": 0.042,
                            "trend_ltf": 0.018,
                            "predict_surge": 61.0,
                            "predict_crash": 12.0,
                        }
                    ]
                },
            }
        raise AssertionError(path)

    async def _post(self, path: str, *, json_payload=None):
        if path == "/predict/batch":
            if self._predict_payload is not None:
                return self._predict_payload
            return {
                "code": 200,
                "msg": "success",
                "data": [
                    {
                        "symbol": "BTCUSDT",
                        "interval": "15m",
                        "surge_prob": 65.2,
                        "crash_prob": 8.4,
                        "trade_bias": "long",
                        "trade_setup_valid": True,
                        "entry_trigger_price": 102345.6,
                        "take_profit_price_base": 104000.0,
                        "stop_loss_price_base": 100800.0,
                        "risk_reward_base": 2.1,
                        "trade_summary": "follow trend",
                    }
                ],
            }
        raise AssertionError(path)


class AnalysisClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_context_merges_leaderboard_and_prediction_fields(self) -> None:
        settings = AnalysisSettings(base_url="http://analysis.local/api/v1", default_predict_interval="15m")
        client = FakeAnalysisClient(settings)

        regime, snapshots, fetched_at = await client.fetch_context(["btcusdt"])

        self.assertEqual(regime["status"], "bullish")
        self.assertIn("BTCUSDT", snapshots)
        snapshot = snapshots["BTCUSDT"]
        self.assertEqual(snapshot.signal, "long")
        self.assertAlmostEqual(snapshot.rating_score, 91.5)
        self.assertAlmostEqual(snapshot.predict_surge, 65.2)
        self.assertAlmostEqual(snapshot.predict_crash, 8.4)
        self.assertEqual(snapshot.trade_bias, "long")
        self.assertTrue(snapshot.trade_setup_valid)
        self.assertAlmostEqual(snapshot.stop_loss_price_base or 0.0, 100800.0)
        self.assertEqual(snapshot.market_regime_recommendation, "long")
        self.assertEqual(snapshot.fetched_at, fetched_at)
        self.assertEqual(snapshot.context_status, "ok")
        self.assertEqual(snapshot.rating_status, "ok")
        self.assertEqual(snapshot.prediction_status, "ok")

    async def test_fetch_context_keeps_symbols_missing_from_leaderboard_with_degraded_context(self) -> None:
        settings = AnalysisSettings(base_url="http://analysis.local/api/v1", default_predict_interval="15m")
        client = FakeAnalysisClient(
            settings,
            predict_payload={
                "code": 200,
                "msg": "success",
                "data": [
                    {
                        "symbol": "ETHUSDT",
                        "interval": "15m",
                        "status": "ok",
                        "surge_prob": 54.0,
                        "crash_prob": 21.0,
                        "trade_bias": "long",
                        "trade_summary": "only prediction context",
                        "generated_at": "2026-03-03T12:01:00+00:00",
                    }
                ],
            },
        )

        _, snapshots, _ = await client.fetch_context(["ethusdt"])

        self.assertIn("ETHUSDT", snapshots)
        snapshot = snapshots["ETHUSDT"]
        self.assertEqual(snapshot.context_status, "degraded")
        self.assertEqual(snapshot.rating_status, "missing")
        self.assertEqual(snapshot.prediction_status, "ok")
        self.assertIn("rating_missing", snapshot.quality_issues)
        self.assertEqual(snapshot.trade_bias, "long")
        self.assertEqual(snapshot.trade_summary, "only prediction context")

    async def test_fetch_context_marks_stale_and_prediction_errors(self) -> None:
        settings = AnalysisSettings(base_url="http://analysis.local/api/v1", default_predict_interval="15m")
        client = FakeAnalysisClient(
            settings,
            leaderboard_payload={
                "code": 200,
                "msg": "success",
                "data": {
                    "stale": True,
                    "generated_at": "2026-03-02T12:00:00+00:00",
                    "items": [
                        {
                            "symbol": "BTCUSDT",
                            "score": 88.1,
                            "signal": "neutral",
                        }
                    ],
                },
            },
            predict_payload={
                "code": 200,
                "msg": "success",
                "data": [
                    {
                        "symbol": "BTCUSDT",
                        "interval": "15m",
                        "status": "error",
                        "error": "ssl failed",
                        "surge_prob": 0.0,
                        "crash_prob": 0.0,
                    }
                ],
            },
        )

        _, snapshots, _ = await client.fetch_context(["BTCUSDT"])

        snapshot = snapshots["BTCUSDT"]
        self.assertEqual(snapshot.context_status, "degraded")
        self.assertEqual(snapshot.rating_status, "stale")
        self.assertEqual(snapshot.prediction_status, "error")
        self.assertIn("rating_stale", snapshot.quality_issues)
        self.assertIn("prediction_error", snapshot.quality_issues)
        self.assertIn("ssl failed", snapshot.trade_summary or "")


if __name__ == "__main__":
    unittest.main()
