from __future__ import annotations

import unittest

from binance_perpetual_rating_service.clients.binance import BinanceFuturesClient
from binance_perpetual_rating_service.config import AppConfig
from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore


class FakeBinanceClient(BinanceFuturesClient):
    def __init__(self, payloads: list[list[list[str]]]) -> None:
        super().__init__(AppConfig(), JsonlStore(3))
        self.payloads = payloads
        self.calls: list[dict[str, object]] = []

    async def _request_json(
        self,
        path: str,
        params: dict[str, object],
        *,
        weight: int,
        cache_namespace: str,
        cache_key: str,
        cache_ttl_seconds: int,
    ):
        self.calls.append({"path": path, "params": dict(params), "cache_key": cache_key})
        return self.payloads.pop(0)


def _build_raw_klines(start_open_time_ms: int, count: int, step_ms: int) -> list[list[str]]:
    rows: list[list[str]] = []
    for index in range(count):
        open_time = start_open_time_ms + index * step_ms
        close_time = open_time + step_ms - 1
        rows.append(
            [
                str(open_time),
                "1.0",
                "2.0",
                "0.5",
                "1.5",
                "100.0",
                str(close_time),
                "150.0",
                "10",
                "0",
                "0",
                "0",
            ]
        )
    return rows


class BinanceClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_klines_splits_large_limit_into_multiple_requests(self) -> None:
        step_ms = 15 * 60 * 1000
        older_chunk = _build_raw_klines(0, 86, step_ms)
        newer_chunk = _build_raw_klines(86 * step_ms, 1500, step_ms)
        client = FakeBinanceClient([newer_chunk, older_chunk])

        candles = await client.get_klines("BTCUSDT", "15m", 1586)

        self.assertEqual(len(candles), 1586)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[0]["params"]["limit"], 1500)
        self.assertEqual(client.calls[1]["params"]["limit"], 86)
        self.assertEqual(client.calls[1]["params"]["endTime"], int(newer_chunk[0][0]) - 1)
        self.assertEqual(candles[0].open_time.timestamp(), 0.0)
        self.assertEqual(
            candles[-1].open_time.timestamp(),
            int(newer_chunk[-1][0]) / 1000,
        )


if __name__ == "__main__":
    unittest.main()
