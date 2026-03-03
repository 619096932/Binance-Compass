from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from binance_perpetual_rating_service.app import build_container, create_app
from binance_perpetual_rating_service.config import save_editable_config
from binance_perpetual_rating_service.storage.jsonl_store import ensure_ts, utc_now


async def asgi_request(
    app,
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    query_string = urlencode(query or {}).encode("ascii")
    request_body = b""
    headers = []
    if body is not None:
        request_body = json.dumps(body).encode("utf-8")
        headers.append((b"content-type", b"application/json"))
        headers.append((b"content-length", str(len(request_body)).encode("ascii")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "headers": headers,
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
        return {"type": "http.request", "body": request_body, "more_body": False}

    async def send(message):
        nonlocal response_status, response_body
        if message["type"] == "http.response.start":
            response_status = message["status"]
        elif message["type"] == "http.response.body":
            response_body += message.get("body", b"")

    await app(scope, receive, send)
    return response_status, json.loads(response_body.decode("utf-8"))


async def asgi_request_text(
    app,
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
) -> tuple[int, str]:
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


class ApiAsgiTest(unittest.IsolatedAsyncioTestCase):
    async def test_health_endpoint(self) -> None:
        app = create_app()
        status, payload = await asgi_request(app, "GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["status"], "ok")

    async def test_recent_logs_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app()
            container = build_container()
            container.config.storage.data_root = container.config.storage.data_root.__class__(tmpdir)
            container.config.ensure_directories()
            await container.log_service.emit(
                task_id="predict_batch-test123",
                task_type="predict_batch",
                source="manual_api",
                phase="batch_start",
                status="running",
                message="开始批量预测",
            )
            app.state.container = container

            status, payload = await asgi_request(app, "GET", "/api/v1/logs/recent", query={"limit": "10"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"][-1]["task_type"], "predict_batch")
            self.assertEqual(payload["data"][-1]["message"], "开始批量预测")

    async def test_preview_routes(self) -> None:
        app = create_app()
        status, payload = await asgi_request(app, "GET", "/preview/api-config")
        self.assertEqual(status, 200)
        self.assertEqual(payload["api_base"], "/api/v1")
        self.assertFalse(payload["cors_required"])

        status, body = await asgi_request_text(app, "GET", "/preview/")
        self.assertEqual(status, 200)
        self.assertIn("币安罗盘", body)

        status, body = await asgi_request_text(app, "GET", "/preview/styles.css")
        self.assertEqual(status, 200)
        self.assertIn(":root", body)

        status, payload = await asgi_request(app, "GET", "/preview/README.md")
        self.assertEqual(status, 404)

    async def test_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app()
            container = build_container()
            container.config.storage.data_root = container.config.storage.data_root.__class__(tmpdir)
            container.config.ensure_directories()
            save_editable_config(container.config)
            app.state.container = container

            status, payload = await asgi_request(app, "GET", "/api/v1/config")
            self.assertEqual(status, 200)
            self.assertIn("rating", payload["data"])
            self.assertIn("predict", payload["data"])

            status, payload = await asgi_request(
                app,
                "PUT",
                "/api/v1/config",
                body={"rating": {"score_mean_periods": 20}},
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["msg"], "Config updated successfully")
            self.assertEqual(container.config.rating.score_mean_periods, 20)

            status, payload = await asgi_request(
                app,
                "PUT",
                "/api/v1/config",
                body={
                    "predict": {
                        "look_ahead_bars": 8,
                        "surge_threshold_pct": 4,
                        "crash_threshold_pct": 3,
                        "max_age_bars": 55,
                        "dynamic_threshold_enabled": False,
                        "volatility_window": 24,
                        "liquidity_bucket_high_quote_volume_24h": 300_000_000,
                        "liquidity_bucket_mid_quote_volume_24h": 60_000_000,
                        "high_liquidity_threshold_multiplier": 2.1,
                        "mid_liquidity_threshold_multiplier": 1.7,
                        "low_liquidity_threshold_multiplier": 1.3,
                    }
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(container.config.predict.look_ahead_bars, 8)
            self.assertEqual(container.config.predict.surge_threshold_pct, 4.0)
            self.assertEqual(container.config.predict.crash_threshold_pct, -3.0)
            self.assertEqual(container.config.predict.max_age_bars, 55)
            self.assertFalse(container.config.predict.dynamic_threshold_enabled)
            self.assertEqual(container.config.predict.volatility_window, 24)
            self.assertEqual(container.config.predict.liquidity_bucket_high_quote_volume_24h, 300_000_000.0)
            self.assertEqual(container.config.predict.liquidity_bucket_mid_quote_volume_24h, 60_000_000.0)
            self.assertEqual(container.config.predict.high_liquidity_threshold_multiplier, 2.1)
            self.assertEqual(container.config.predict.mid_liquidity_threshold_multiplier, 1.7)
            self.assertEqual(container.config.predict.low_liquidity_threshold_multiplier, 1.3)

            status, payload = await asgi_request(app, "GET", "/api/v1/config")
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["predict"]["look_ahead_bars"], 8)
            self.assertEqual(payload["data"]["predict"]["volatility_window"], 24)
            self.assertFalse(payload["data"]["predict"]["dynamic_threshold_enabled"])

    async def test_rating_requires_background_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app()
            container = build_container()
            container.config.storage.data_root = container.config.storage.data_root.__class__(tmpdir)
            container.config.ensure_directories()
            app.state.container = container

            status, payload = await asgi_request(app, "GET", "/api/v1/rating/regime")
            self.assertEqual(status, 503)
            self.assertEqual(payload["msg"], "分析服务尚未产出首轮结果，请稍后再试")

    async def test_rating_reads_existing_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app()
            container = build_container()
            container.config.storage.data_root = container.config.storage.data_root.__class__(tmpdir)
            container.config.ensure_directories()
            ts = ensure_ts()
            await container.store.append(
                container.config.storage.rating_snapshot_path,
                [
                    {
                        "ts": ts,
                        "trend_interval": "1h",
                        "entry_interval": "15m",
                        "active_symbols": ["BTCUSDT"],
                        "all_symbol_count": 1,
                        "scores": [],
                        "long_candidates": [],
                        "short_candidates": [],
                        "market_regime": {
                            "status": "bullish",
                            "status_label": "多头阶段 (Bullish)",
                            "confidence": 0.8,
                            "strength_index": 0.5,
                            "breadth_index": 0.4,
                            "volatility_regime": "normal",
                            "trade_recommendation": "long",
                            "recommendation_desc": "ok",
                            "summary": "ok",
                            "diagnostics": {},
                        },
                    }
                ],
            )
            app.state.container = container

            status, payload = await asgi_request(app, "GET", "/api/v1/rating/regime")
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["status"], "bullish")

    async def test_rating_leaderboard_supports_symbols_and_freshness(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app()
            container = build_container()
            container.config.storage.data_root = container.config.storage.data_root.__class__(tmpdir)
            container.config.ensure_directories()
            now = utc_now()
            snapshot_times = [
                ensure_ts(now - timedelta(minutes=30)),
                ensure_ts(now - timedelta(minutes=20)),
                ensure_ts(now - timedelta(minutes=10)),
            ]
            await container.store.append(
                container.config.storage.rating_snapshot_path,
                [
                    {
                        "ts": snapshot_times[0],
                        "trend_interval": "1h",
                        "entry_interval": "15m",
                        "active_symbols": ["BTCUSDT", "ETHUSDT"],
                        "all_symbol_count": 2,
                        "scores": [
                            {
                                "symbol": "BTCUSDT",
                                "score": 72.0,
                                "volatility_score": 0.8,
                                "trend_score": 0.7,
                                "liquidity_score": 0.9,
                                "diagnostics": {
                                    "signal_strength_raw": 75.0,
                                    "trend_htf_strength": 0.02,
                                    "trend_ltf_strength": 0.01,
                                    "oi_change_24h": 0.01,
                                },
                            },
                            {
                                "symbol": "ETHUSDT",
                                "score": 61.0,
                                "volatility_score": 0.7,
                                "trend_score": 0.6,
                                "liquidity_score": 0.8,
                                "diagnostics": {
                                    "signal_strength_raw": 55.0,
                                    "trend_htf_strength": -0.01,
                                    "trend_ltf_strength": -0.005,
                                    "oi_change_24h": -0.01,
                                },
                            },
                        ],
                        "long_candidates": ["BTCUSDT"],
                        "short_candidates": ["ETHUSDT"],
                        "market_regime": {
                            "status": "bullish",
                            "status_label": "多头阶段 (Bullish)",
                            "confidence": 0.8,
                            "strength_index": 0.5,
                            "breadth_index": 0.4,
                            "volatility_regime": "normal",
                            "trade_recommendation": "long",
                            "recommendation_desc": "ok",
                            "summary": "ok",
                            "diagnostics": {},
                        },
                    },
                    {
                        "ts": snapshot_times[1],
                        "trend_interval": "1h",
                        "entry_interval": "15m",
                        "active_symbols": ["BTCUSDT", "ETHUSDT"],
                        "all_symbol_count": 2,
                        "scores": [],
                        "long_candidates": ["BTCUSDT"],
                        "short_candidates": ["ETHUSDT"],
                        "market_regime": {
                            "status": "bullish",
                            "status_label": "多头阶段 (Bullish)",
                            "confidence": 0.8,
                            "strength_index": 0.5,
                            "breadth_index": 0.4,
                            "volatility_regime": "normal",
                            "trade_recommendation": "long",
                            "recommendation_desc": "ok",
                            "summary": "ok",
                            "diagnostics": {},
                        },
                    },
                    {
                        "ts": snapshot_times[2],
                        "trend_interval": "1h",
                        "entry_interval": "15m",
                        "active_symbols": ["BTCUSDT", "ETHUSDT"],
                        "all_symbol_count": 2,
                        "scores": [
                            {
                                "symbol": "BTCUSDT",
                                "score": 74.0,
                                "volatility_score": 0.82,
                                "trend_score": 0.73,
                                "liquidity_score": 0.92,
                                "diagnostics": {
                                    "signal_strength_raw": 77.0,
                                    "trend_htf_strength": 0.021,
                                    "trend_ltf_strength": 0.012,
                                    "oi_change_24h": 0.015,
                                },
                            },
                            {
                                "symbol": "ETHUSDT",
                                "score": 58.0,
                                "volatility_score": 0.68,
                                "trend_score": 0.55,
                                "liquidity_score": 0.8,
                                "diagnostics": {
                                    "signal_strength_raw": 50.0,
                                    "trend_htf_strength": -0.012,
                                    "trend_ltf_strength": -0.007,
                                    "oi_change_24h": -0.02,
                                },
                            },
                        ],
                        "long_candidates": ["BTCUSDT"],
                        "short_candidates": ["ETHUSDT"],
                        "market_regime": {
                            "status": "bullish",
                            "status_label": "多头阶段 (Bullish)",
                            "confidence": 0.8,
                            "strength_index": 0.5,
                            "breadth_index": 0.4,
                            "volatility_regime": "normal",
                            "trade_recommendation": "long",
                            "recommendation_desc": "ok",
                            "summary": "ok",
                            "diagnostics": {},
                        },
                    },
                ],
            )
            await container.store.append(
                container.config.storage.rating_history_dir / "BTCUSDT.jsonl",
                [
                    {"ts": snapshot_times[0], "s": 70.0, "sr": 60.0, "tr": 0.01, "m": 0.01, "a": 1.0},
                    {"ts": snapshot_times[1], "s": 72.0, "sr": 65.0, "tr": 0.012, "m": 0.012, "a": 1.0},
                    {"ts": snapshot_times[2], "s": 74.0, "sr": 77.0, "tr": 0.014, "m": 0.014, "a": 1.0},
                ],
            )
            await container.store.append(
                container.config.storage.rating_history_dir / "ETHUSDT.jsonl",
                [
                    {"ts": snapshot_times[0], "s": 64.0, "sr": 58.0, "tr": -0.01, "m": -0.01, "a": 1.0},
                    {"ts": snapshot_times[1], "s": 61.0, "sr": 54.0, "tr": -0.012, "m": -0.012, "a": 1.0},
                    {"ts": snapshot_times[2], "s": 58.0, "sr": 50.0, "tr": -0.013, "m": -0.013, "a": 1.0},
                ],
            )
            app.state.container = container

            status, payload = await asgi_request(
                app,
                "GET",
                "/api/v1/rating/leaderboard",
                query={"symbols": "btc", "page": "1", "size": "10", "sort_col": "score", "sort_desc": "true", "filter": "all"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["total"], 1)
            self.assertEqual(payload["data"]["items"][0]["symbol"], "BTCUSDT")
            self.assertEqual(payload["data"]["requested_symbols"], ["BTCUSDT"])
            self.assertEqual(payload["data"]["generated_at"], snapshot_times[2])
            self.assertFalse(payload["data"]["freshness"]["is_stale"])
            self.assertEqual(payload["data"]["items"][0]["score_history"], [70.0, 72.0, 74.0])


if __name__ == "__main__":
    unittest.main()
