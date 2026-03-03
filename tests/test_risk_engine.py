from __future__ import annotations

import unittest

from binance_perpetual_risk_monitor.config import RiskMonitorConfig
from binance_perpetual_risk_monitor.domain import AnalysisSnapshot, MarketSnapshot, PositionSnapshot
from binance_perpetual_risk_monitor.risk_engine import RiskEngine
from binance_perpetual_risk_monitor.timeutils import ensure_ts


def build_position() -> PositionSnapshot:
    return PositionSnapshot(
        symbol="ALTUSDT",
        position_side="LONG",
        position_amt=1000.0,
        entry_price=1.0,
        break_even_price=1.0,
        mark_price=0.98,
        liquidation_price=0.7,
        unrealized_pnl=-20.0,
        margin_type="cross",
        isolated_wallet=0.0,
        notional=980.0,
        margin_asset="USDT",
        initial_margin=98.0,
        maint_margin=15.0,
        position_initial_margin=98.0,
        open_order_initial_margin=0.0,
        leverage=10.0,
        adl=1,
        update_time=1,
    )


def build_analysis(**overrides) -> AnalysisSnapshot:
    payload = {
        "symbol": "ALTUSDT",
        "rating_score": 78.0,
        "score_growth": 2.6,
        "score_mean": 74.0,
        "signal": "long",
        "signal_strength": 68.0,
        "trend_htf": 0.024,
        "trend_ltf": 0.011,
        "predict_surge": 59.0,
        "predict_crash": 18.0,
        "trade_bias": "long",
        "context_status": "ok",
        "rating_status": "ok",
        "prediction_status": "ok",
        "fetched_at": ensure_ts(),
    }
    payload.update(overrides)
    return AnalysisSnapshot(**payload)


class RiskEngineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = RiskMonitorConfig()
        self.engine = RiskEngine(self.config)
        self.now_ts = ensure_ts()

    def test_missing_analysis_does_not_become_zero_risk(self) -> None:
        position = build_position()
        market = MarketSnapshot(
            symbol="ALTUSDT",
            mark_price=0.98,
            index_price=0.99,
            funding_rate=0.0001,
            futures_bid=0.979,
            futures_ask=0.981,
            top5_bid_qty=6000.0,
            top5_ask_qty=14000.0,
            top5_bid_notional=5874.0,
            top5_ask_notional=13734.0,
            top5_imbalance=-0.4,
            last_market_event_ts=self.now_ts,
        )

        risk = self.engine.evaluate(position, market, analysis=None)

        self.assertGreater(risk.factor_scores["data_quality"], 0.0)
        self.assertIn("analysis_missing", risk.reasons)
        self.assertGreater(risk.risk_score, 10.0)

    def test_severe_basis_dislocation_is_not_overly_damped(self) -> None:
        position = build_position()
        market = MarketSnapshot(
            symbol="ALTUSDT",
            mark_price=0.95,
            index_price=0.99,
            funding_rate=-0.0002,
            futures_bid=0.949,
            futures_ask=0.951,
            spot_bid=0.999,
            spot_ask=1.001,
            top5_bid_qty=8000.0,
            top5_ask_qty=9000.0,
            top5_bid_notional=7592.0,
            top5_ask_notional=8559.0,
            top5_imbalance=-0.0588,
            last_market_event_ts=self.now_ts,
        )
        analysis = AnalysisSnapshot(
            symbol="ALTUSDT",
            context_status="ok",
            rating_status="ok",
            prediction_status="ok",
            fetched_at=self.now_ts,
        )

        risk = self.engine.evaluate(position, market, analysis)

        self.assertGreaterEqual(risk.factor_scores["basis"], 90.0)
        self.assertGreaterEqual(risk.risk_score, 35.0)
        self.assertIn("basis_dislocation", risk.reasons)

    def test_stale_rating_and_prediction_error_raise_context_penalty(self) -> None:
        position = build_position()
        market = MarketSnapshot(
            symbol="ALTUSDT",
            mark_price=0.98,
            index_price=0.99,
            futures_bid=0.979,
            futures_ask=0.981,
            last_market_event_ts=self.now_ts,
        )
        analysis = AnalysisSnapshot(
            symbol="ALTUSDT",
            context_status="degraded",
            rating_status="stale",
            prediction_status="error",
            prediction_error="ssl failed",
            quality_issues=["rating_stale", "prediction_error"],
            fetched_at=self.now_ts,
        )

        risk = self.engine.evaluate(position, market, analysis)

        self.assertGreaterEqual(risk.factor_scores["data_quality"], 35.0)
        self.assertIn("analysis_stale", risk.reasons)
        self.assertIn("prediction_error", risk.reasons)

    def test_unrealized_loss_enters_position_performance_factor(self) -> None:
        market = MarketSnapshot(
            symbol="ALTUSDT",
            mark_price=0.98,
            index_price=0.98,
            futures_bid=0.979,
            futures_ask=0.981,
            top5_bid_qty=6000.0,
            top5_ask_qty=6200.0,
            top5_bid_notional=5874.0,
            top5_ask_notional=6082.0,
            last_market_event_ts=self.now_ts,
        )
        analysis = build_analysis(fetched_at=self.now_ts)
        losing = build_position()
        winning = build_position()
        winning.mark_price = 1.04
        winning.notional = 1040.0
        winning.unrealized_pnl = 40.0

        losing_risk = self.engine.evaluate(losing, market, analysis)
        winning_risk = self.engine.evaluate(winning, market, analysis)

        self.assertGreater(losing_risk.factor_scores["position_performance"], 0.0)
        self.assertEqual(winning_risk.factor_scores["position_performance"], 0.0)
        self.assertGreater(losing_risk.risk_score, winning_risk.risk_score)
        self.assertIn("drawdown_pressure", losing_risk.reasons)

    def test_analysis_trend_deterioration_uses_score_growth_and_trend_fields(self) -> None:
        market = MarketSnapshot(
            symbol="ALTUSDT",
            mark_price=0.99,
            index_price=0.99,
            futures_bid=0.989,
            futures_ask=0.991,
            top5_bid_qty=9000.0,
            top5_ask_qty=9500.0,
            top5_bid_notional=8901.0,
            top5_ask_notional=9414.5,
            last_market_event_ts=self.now_ts,
        )
        position = build_position()
        healthy = build_analysis(fetched_at=self.now_ts)
        deteriorated = build_analysis(
            rating_score=46.0,
            score_growth=-6.5,
            score_mean=70.0,
            signal_strength=28.0,
            trend_htf=-0.018,
            trend_ltf=-0.009,
            predict_surge=17.0,
            predict_crash=61.0,
            trade_bias="short",
            fetched_at=self.now_ts,
        )

        healthy_risk = self.engine.evaluate(position, market, healthy)
        deteriorated_risk = self.engine.evaluate(position, market, deteriorated)

        self.assertLess(healthy_risk.factor_scores["analysis_trend"], 15.0)
        self.assertGreater(deteriorated_risk.factor_scores["analysis_trend"], 55.0)
        self.assertGreater(deteriorated_risk.risk_score, healthy_risk.risk_score)
        self.assertIn("trend_deterioration", deteriorated_risk.reasons)


if __name__ == "__main__":
    unittest.main()
