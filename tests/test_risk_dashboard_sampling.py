from __future__ import annotations

import unittest

from binance_perpetual_risk_monitor.domain import AnalysisSnapshot, BalanceSnapshot, PositionRiskSnapshot, PositionSnapshot
from binance_perpetual_risk_monitor.state import RiskState


class RiskDashboardSamplingTest(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_snapshot_uses_bucket_average_and_tracks_10m_mean(self) -> None:
        state = RiskState(history_limit=40, dashboard_average_window_secs=600)
        position = PositionSnapshot(
            symbol="BTCUSDT",
            position_side="LONG",
            position_amt=0.1,
            entry_price=100000.0,
            break_even_price=100010.0,
            mark_price=100500.0,
            liquidation_price=90000.0,
            unrealized_pnl=50.0,
            margin_type="cross",
            isolated_wallet=0.0,
            notional=10050.0,
            margin_asset="USDT",
            initial_margin=1000.0,
            maint_margin=100.0,
            position_initial_margin=1000.0,
            open_order_initial_margin=0.0,
            leverage=10.0,
            adl=0,
            update_time=1,
        )

        await state.upsert_positions([position], replace=True)
        await state.upsert_balances([
            BalanceSnapshot(
                asset="USDT",
                balance=100.0,
                cross_wallet_balance=100.0,
                cross_unpnl=10.0,
                available_balance=80.0,
                max_withdraw_amount=80.0,
                update_time=1,
            )
        ])
        await state.upsert_position_risks(
            [
                PositionRiskSnapshot(
                    symbol="BTCUSDT",
                    position_side="LONG",
                    position_amt=0.1,
                    notional=10050.0,
                    mark_price=100500.0,
                    unrealized_pnl=50.0,
                    unrealized_pnl_pct=0.5,
                    risk_score=20.0,
                    risk_level="LOW",
                    generated_at="2026-03-03T12:00:00+00:00",
                )
            ],
            {
                "aggregate_risk_score": 20.0,
                "aggregate_risk_level": "LOW",
                "position_count": 1,
                "high_risk_positions": 0,
                "critical_positions": 0,
                "max_position_risk": 20.0,
                "generated_at": "2026-03-03T12:00:00+00:00",
            },
        )
        await state.collect_dashboard_sample(ts="2026-03-03T12:00:05+00:00")

        await state.upsert_balances([
            BalanceSnapshot(
                asset="USDT",
                balance=100.0,
                cross_wallet_balance=100.0,
                cross_unpnl=30.0,
                available_balance=70.0,
                max_withdraw_amount=70.0,
                update_time=2,
            )
        ])
        await state.upsert_position_risks(
            [
                PositionRiskSnapshot(
                    symbol="BTCUSDT",
                    position_side="LONG",
                    position_amt=0.1,
                    notional=10050.0,
                    mark_price=100500.0,
                    unrealized_pnl=50.0,
                    unrealized_pnl_pct=0.5,
                    risk_score=40.0,
                    risk_level="ELEVATED",
                    generated_at="2026-03-03T12:00:20+00:00",
                )
            ],
            {
                "aggregate_risk_score": 40.0,
                "aggregate_risk_level": "ELEVATED",
                "position_count": 1,
                "high_risk_positions": 0,
                "critical_positions": 0,
                "max_position_risk": 40.0,
                "generated_at": "2026-03-03T12:00:20+00:00",
            },
        )
        await state.collect_dashboard_sample(ts="2026-03-03T12:00:25+00:00")

        dashboard = await state.flush_dashboard_snapshot(ts="2026-03-03T12:00:30+00:00")
        summary = dashboard["account"]["summary"]
        row = dashboard["positions"][0]

        self.assertEqual(summary["aggregate_risk_score"], 30.0)
        self.assertEqual(summary["aggregate_risk_avg_10m"], 30.0)
        self.assertEqual(summary["account_equity"], 120.0)
        self.assertEqual(row["risk"]["risk_score"], 30.0)
        self.assertEqual(row["risk"]["risk_score_avg_10m"], 30.0)
        self.assertEqual(len(dashboard["account"]["curve"]), 1)
        self.assertEqual(len(row["risk_history"]), 1)

    async def test_closed_position_prunes_position_caches_and_dashboard_rows(self) -> None:
        state = RiskState(history_limit=40, dashboard_average_window_secs=600)
        position = PositionSnapshot(
            symbol="ETHUSDT",
            position_side="LONG",
            position_amt=1.0,
            entry_price=3000.0,
            break_even_price=3001.0,
            mark_price=3010.0,
            liquidation_price=2000.0,
            unrealized_pnl=10.0,
            margin_type="cross",
            isolated_wallet=0.0,
            notional=3010.0,
            margin_asset="USDT",
            initial_margin=300.0,
            maint_margin=30.0,
            position_initial_margin=300.0,
            open_order_initial_margin=0.0,
            leverage=10.0,
            adl=0,
            update_time=1,
        )
        await state.upsert_positions([position], replace=True)
        await state.update_market("ETHUSDT", {"mark_price": 3010.0})
        await state.set_analysis(
            regime=None,
            snapshots={"ETHUSDT": AnalysisSnapshot(symbol="ETHUSDT", signal="long", context_status="ok")},
            fetched_at="2026-03-03T12:00:00+00:00",
        )
        await state.upsert_position_risks(
            [
                PositionRiskSnapshot(
                    symbol="ETHUSDT",
                    position_side="LONG",
                    position_amt=1.0,
                    notional=3010.0,
                    mark_price=3010.0,
                    unrealized_pnl=10.0,
                    unrealized_pnl_pct=0.33,
                    risk_score=42.0,
                    risk_level="ELEVATED",
                    generated_at="2026-03-03T12:00:00+00:00",
                )
            ],
            {
                "aggregate_risk_score": 42.0,
                "aggregate_risk_level": "ELEVATED",
                "position_count": 1,
                "high_risk_positions": 0,
                "critical_positions": 0,
                "max_position_risk": 42.0,
                "generated_at": "2026-03-03T12:00:00+00:00",
            },
        )
        await state.record_dashboard_snapshot(ts="2026-03-03T12:00:30+00:00")

        await state.upsert_positions([], replace=True)
        dashboard = await state.dashboard_view()
        all_context = await state.all_context()

        self.assertEqual(dashboard["positions"], [])
        self.assertEqual(dashboard["account"]["summary"]["position_count"], 0)
        self.assertEqual(dashboard["account"]["summary"]["aggregate_risk_score"], 0.0)
        self.assertEqual(all_context["market"], {})
        self.assertEqual(all_context["analysis"], {})
        self.assertEqual(all_context["position_risks"], {})


if __name__ == "__main__":
    unittest.main()
