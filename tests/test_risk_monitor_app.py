from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlencode

from binance_perpetual_risk_monitor.app import build_container, create_app
from binance_perpetual_risk_monitor.config import RiskMonitorConfig
from binance_perpetual_risk_monitor.domain import AnalysisSnapshot, BalanceSnapshot, PositionSnapshot


async def asgi_request(app, method: str, path: str, *, query: dict[str, str] | None = None):
    query_string = urlencode(query or {}).encode("ascii")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    response_status = 500
    response_body = b""
    request_sent = False

    async def receive():
        nonlocal request_sent
        if request_sent:
            return {"type": "http.disconnect"}
        request_sent = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal response_status, response_body
        if message["type"] == "http.response.start":
            response_status = message["status"]
        elif message["type"] == "http.response.body":
            response_body += message.get("body", b"")

    await app(scope, receive, send)
    return response_status, json.loads(response_body.decode("utf-8"))


async def asgi_request_text(app, method: str, path: str, *, query: dict[str, str] | None = None):
    query_string = urlencode(query or {}).encode("ascii")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    response_status = 500
    response_body = b""
    request_sent = False

    async def receive():
        nonlocal request_sent
        if request_sent:
            return {"type": "http.disconnect"}
        request_sent = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal response_status, response_body
        if message["type"] == "http.response.start":
            response_status = message["status"]
        elif message["type"] == "http.response.body":
            response_body += message.get("body", b"")

    await app(scope, receive, send)
    return response_status, response_body.decode("utf-8")


class RiskMonitorApiTest(unittest.IsolatedAsyncioTestCase):
    async def test_risk_api_exposes_positions_alerts_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            config = RiskMonitorConfig()
            config.storage.data_root = Path(tmpdir)
            config.ensure_directories()
            container = build_container(config)

            balance = BalanceSnapshot(
                asset="USDT",
                balance=1000.0,
                cross_wallet_balance=900.0,
                cross_unpnl=10.0,
                available_balance=850.0,
                max_withdraw_amount=850.0,
                update_time=1,
            )
            position = PositionSnapshot(
                symbol="BTCUSDT",
                position_side="LONG",
                position_amt=0.2,
                entry_price=100000.0,
                break_even_price=100050.0,
                mark_price=101000.0,
                liquidation_price=85000.0,
                unrealized_pnl=200.0,
                margin_type="cross",
                isolated_wallet=0.0,
                notional=20200.0,
                margin_asset="USDT",
                initial_margin=2020.0,
                maint_margin=110.0,
                position_initial_margin=2020.0,
                open_order_initial_margin=0.0,
                leverage=10.0,
                adl=0,
                update_time=1,
            )
            analysis = AnalysisSnapshot(
                symbol="BTCUSDT",
                rating_score=88.0,
                score_growth=3.0,
                score_mean=80.0,
                signal="long",
                signal_strength=75.0,
                trend_htf=0.03,
                trend_ltf=0.01,
                predict_surge=64.0,
                predict_crash=9.0,
                trade_bias="long",
                trade_setup_valid=True,
                stop_loss_price_base=99500.0,
                market_regime_status="bullish",
                market_regime_recommendation="long",
                market_regime_confidence=0.81,
            )
            await container.state.upsert_balances([balance])
            await container.state.upsert_positions([position], replace=True)
            await container.state.update_market(
                "BTCUSDT",
                {
                    "mark_price": 101000.0,
                    "futures_bid": 100995.0,
                    "futures_ask": 101005.0,
                    "spot_bid": 100990.0,
                    "spot_ask": 101000.0,
                },
            )
            await container.state.set_analysis(
                regime={
                    "status": "bullish",
                    "trade_recommendation": "long",
                    "confidence": 0.81,
                },
                snapshots={"BTCUSDT": analysis},
                fetched_at="2026-03-03T12:00:00+00:00",
            )
            risk = container.risk_engine.evaluate(position, await container.state.market_view("BTCUSDT"), analysis)
            summary = container.risk_engine.summarize_account(
                [position],
                [risk],
                {"user_stream": {"status": "connected"}},
            )
            await container.state.upsert_position_risks([risk], summary)
            await container.state.record_dashboard_snapshot(ts="2026-03-03T12:00:01+00:00")
            await container.alert_stream.emit({"level": "WARN", "title": "test-alert", "message": "warn"})
            await container.event_stream.emit({"level": "info", "category": "system", "message": "test-event"})

            app = create_app(container)

            status, payload = await asgi_request(app, "GET", "/health")
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["service"], "position-risk-monitor")

            status, payload = await asgi_request(app, "GET", "/api/v1/risk/positions")
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"][0]["symbol"], "BTCUSDT")
            self.assertIn("risk", payload["data"][0])
            self.assertIn("risk_history", payload["data"][0])

            status, payload = await asgi_request(app, "GET", "/api/v1/risk/dashboard")
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["positions"][0]["symbol"], "BTCUSDT")
            self.assertGreaterEqual(len(payload["data"]["account"]["curve"]), 1)
            self.assertGreaterEqual(len(payload["data"]["positions"][0]["risk_history"]), 1)
            self.assertIn("aggregate_risk_avg_10m", payload["data"]["account"]["summary"])
            self.assertIn("risk_score_avg_10m", payload["data"]["positions"][0]["risk"])
            self.assertIn("total_available_balance_realtime", payload["data"]["account"]["summary"])

            status, payload = await asgi_request(app, "GET", "/api/v1/risk/positions/BTCUSDT")
            self.assertEqual(status, 200)
            self.assertEqual(len(payload["data"]), 1)

            status, payload = await asgi_request(app, "GET", "/api/v1/risk/alerts/recent", query={"limit": "5"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"][-1]["title"], "test-alert")

            status, payload = await asgi_request(app, "GET", "/api/v1/risk/events/recent", query={"limit": "5"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"][-1]["message"], "test-event")

            await container.close()

    async def test_risk_preview_routes(self) -> None:
        container = build_container()
        app = create_app(container)

        status, payload = await asgi_request(app, "GET", "/preview/api-config")
        self.assertEqual(status, 200)
        self.assertEqual(payload["api_base"], "/api/v1")
        self.assertEqual(payload["preview_base"], "/preview")

        status, body = await asgi_request_text(app, "GET", "/preview/")
        self.assertEqual(status, 200)
        self.assertIn("币安罗盘 风险看板", body)

        status, body = await asgi_request_text(app, "GET", "/preview/styles.css")
        self.assertEqual(status, 200)
        self.assertIn(":root", body)

        status, payload = await asgi_request(app, "GET", "/preview/README.md")
        self.assertEqual(status, 404)

        await container.close()


if __name__ == "__main__":
    unittest.main()
