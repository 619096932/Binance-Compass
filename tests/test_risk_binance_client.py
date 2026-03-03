from __future__ import annotations

import unittest

from binance_perpetual_risk_monitor.clients.binance_private import BinancePrivateClient
from binance_perpetual_risk_monitor.config import BinanceSettings, NetworkSettings, StreamSettings


class FakeBinancePrivateClient(BinancePrivateClient):
    __slots__ = ("last_request",)

    async def _request_json(self, base_url: str, method: str, path: str, *, params=None):
        self.last_request = {
            "base_url": base_url,
            "method": method,
            "path": path,
            "params": params or {},
        }
        if path == "/fapi/v1/time":
            return {"serverTime": 1_700_000_000_000}
        if path == "/fapi/v3/positionRisk":
            return [
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.25",
                    "positionSide": "BOTH",
                    "entryPrice": "100000",
                    "breakEvenPrice": "100050",
                    "markPrice": "101000",
                    "liquidationPrice": "85000",
                    "unRealizedProfit": "250",
                    "marginType": "cross",
                    "isolatedWallet": "0",
                    "notional": "25250",
                    "marginAsset": "USDT",
                    "initialMargin": "2525",
                    "maintMargin": "120",
                    "positionInitialMargin": "2525",
                    "openOrderInitialMargin": "0",
                    "leverage": "10",
                    "adl": "0",
                    "updateTime": "1234567890",
                }
            ]
        return {"symbols": []}


class BinancePrivateClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_position_risk_parses_signed_rest_payload(self) -> None:
        client = FakeBinancePrivateClient(
            BinanceSettings(api_key="key", api_secret="secret"),
            NetworkSettings(),
            StreamSettings(),
        )

        positions = await client.get_position_risk()

        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0].symbol, "BTCUSDT")
        self.assertEqual(positions[0].position_side, "LONG")
        self.assertAlmostEqual(positions[0].mark_price, 101000.0)
        self.assertEqual(client.last_request["base_url"], client.binance.rest_base_url)
        self.assertIn("signature", client.last_request["params"])

    async def test_market_stream_urls_include_required_channels(self) -> None:
        client = BinancePrivateClient(
            BinanceSettings(),
            NetworkSettings(),
            StreamSettings(futures_depth_levels=5, futures_depth_speed="100ms"),
        )
        futures_url = client.futures_market_stream_url(["BTCUSDT"])
        spot_url = client.spot_market_stream_url(["BTCUSDT"])

        self.assertIn("btcusdt@markPrice@1s", futures_url)
        self.assertIn("btcusdt@depth5@100ms", futures_url)
        self.assertIn("btcusdt@aggTrade", futures_url)
        self.assertIn("btcusdt@bookTicker", spot_url)
        self.assertIn("btcusdt@miniTicker", spot_url)


if __name__ == "__main__":
    unittest.main()
