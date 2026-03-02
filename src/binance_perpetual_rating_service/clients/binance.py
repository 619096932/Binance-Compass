from __future__ import annotations

import asyncio
import json
import socket
import ssl
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..config import AppConfig
from ..domain import Candle, OpenInterestPoint
from ..storage.jsonl_store import JsonlStore, parse_ts, utc_now
from ..timeframes import interval_to_seconds


class BinanceClientError(RuntimeError):
    """Raised when Binance returns an error."""


class WeightedRateLimiter:
    def __init__(self, capacity_per_minute: int, max_parallel_requests: int) -> None:
        self.capacity_per_minute = float(capacity_per_minute)
        self._tokens = float(capacity_per_minute)
        self._last_refill = time.monotonic()
        self._token_lock = asyncio.Lock()
        self._parallel = asyncio.Semaphore(max_parallel_requests)

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._last_refill = now
        refill_amount = elapsed * (self.capacity_per_minute / 60.0)
        self._tokens = min(self.capacity_per_minute, self._tokens + refill_amount)

    @asynccontextmanager
    async def reserve(self, weight: int):
        await self._parallel.acquire()
        try:
            while True:
                async with self._token_lock:
                    self._refill()
                    if self._tokens >= weight:
                        self._tokens -= weight
                        break
                    missing = weight - self._tokens
                wait_seconds = max(missing / (self.capacity_per_minute / 60.0), 0.05)
                await asyncio.sleep(wait_seconds)
            yield
        finally:
            self._parallel.release()


class BinanceFuturesClient:
    BASE_URL = "https://fapi.binance.com"
    MAX_KLINE_LIMIT = 1500

    def __init__(self, config: AppConfig, store: JsonlStore) -> None:
        self.config = config
        self.store = store
        self._limiter = WeightedRateLimiter(
            capacity_per_minute=config.rate_limit.max_weight_per_minute,
            max_parallel_requests=config.rate_limit.max_parallel_requests,
        )
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self._request_timeout = max(config.network.request_timeout_seconds, 5)
        self._retry_attempts = max(config.network.retry_attempts, 0)
        self._retry_backoff_seconds = max(config.network.retry_backoff_seconds, 0.0)
        self._ssl_context = self._build_ssl_context()

    async def get_exchange_info(self) -> dict[str, Any]:
        return await self._request_json(
            "/fapi/v1/exchangeInfo",
            {},
            weight=self.config.rate_limit.exchange_info_weight,
            cache_namespace="exchange_info",
            cache_key="exchange_info",
            cache_ttl_seconds=60 * 60,
        )

    async def get_ticker_24h(self) -> list[dict[str, Any]]:
        payload = await self._request_json(
            "/fapi/v1/ticker/24hr",
            {},
            weight=self.config.rate_limit.ticker_weight,
            cache_namespace="ticker_24h",
            cache_key="ticker_24h",
            cache_ttl_seconds=60,
        )
        if isinstance(payload, list):
            return payload
        raise BinanceClientError("Unexpected 24h ticker payload")

    async def get_klines(
        self,
        symbol: str,
        interval: str,
        limit: int,
        *,
        cache_ttl_seconds: int | None = None,
    ) -> list[Candle]:
        if limit <= 0:
            return []

        if cache_ttl_seconds is None:
            cache_ttl_seconds = self._default_kline_cache_ttl(interval)
        if limit <= self.MAX_KLINE_LIMIT:
            payload = await self._request_json(
                "/fapi/v1/klines",
                {"symbol": symbol, "interval": interval, "limit": limit},
                weight=self.config.rate_limit.kline_weight,
                cache_namespace="klines",
                cache_key=f"{symbol}_{interval}_{limit}",
                cache_ttl_seconds=cache_ttl_seconds,
            )
            return self._parse_kline_payload(payload)

        remaining = limit
        end_time: int | None = None
        chunks: list[list[Any]] = []
        while remaining > 0:
            batch_limit = min(remaining, self.MAX_KLINE_LIMIT)
            params: dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": batch_limit}
            cache_key = f"{symbol}_{interval}_{batch_limit}"
            if end_time is not None:
                params["endTime"] = end_time
                cache_key = f"{cache_key}_{end_time}"
            payload = await self._request_json(
                "/fapi/v1/klines",
                params,
                weight=self.config.rate_limit.kline_weight,
                cache_namespace="klines",
                cache_key=cache_key,
                cache_ttl_seconds=cache_ttl_seconds,
            )
            parsed = self._parse_kline_payload(payload)
            if not parsed:
                break
            chunks.append(payload)
            remaining -= len(parsed)
            if len(parsed) < batch_limit:
                break
            end_time = int(payload[0][0]) - 1

        merged_payload: list[Any] = []
        for chunk in reversed(chunks):
            merged_payload.extend(chunk)
        candles = self._parse_kline_payload(merged_payload)
        if len(candles) > limit:
            candles = candles[-limit:]
        return candles

    async def get_funding_rate(self, symbol: str, limit: int = 1) -> list[float]:
        payload = await self._request_json(
            "/fapi/v1/fundingRate",
            {"symbol": symbol, "limit": limit},
            weight=self.config.rate_limit.funding_weight,
            cache_namespace="funding",
            cache_key=f"{symbol}_{limit}",
            cache_ttl_seconds=5 * 60,
        )
        if not isinstance(payload, list):
            return []
        return [float(item.get("fundingRate", 0.0)) for item in payload]

    async def get_open_interest_history(
        self,
        symbol: str,
        period: str = "1h",
        limit: int = 25,
    ) -> list[OpenInterestPoint]:
        payload = await self._request_json(
            "/futures/data/openInterestHist",
            {"symbol": symbol, "period": period, "limit": limit},
            weight=self.config.rate_limit.open_interest_weight,
            cache_namespace="open_interest",
            cache_key=f"{symbol}_{period}_{limit}",
            cache_ttl_seconds=5 * 60,
        )
        if not isinstance(payload, list):
            return []
        result: list[OpenInterestPoint] = []
        for item in payload:
            result.append(
                OpenInterestPoint(
                    timestamp=parse_ts_from_millis(int(item.get("timestamp", 0))),
                    open_interest=float(item.get("sumOpenInterest", 0.0)),
                )
            )
        return result

    async def _request_json(
        self,
        path: str,
        params: dict[str, Any],
        *,
        weight: int,
        cache_namespace: str,
        cache_key: str,
        cache_ttl_seconds: int,
    ) -> Any:
        if cache_ttl_seconds > 0:
            cached = await self._read_cache(cache_namespace, cache_key, cache_ttl_seconds)
            if cached is not None:
                return cached

        query = urlencode(sorted(params.items()))
        inflight_key = f"{path}?{query}"
        if inflight_key in self._inflight:
            return await self._inflight[inflight_key]

        async def _runner() -> Any:
            async with self._limiter.reserve(weight):
                url = f"{self.BASE_URL}{path}"
                if query:
                    url = f"{url}?{query}"
                payload = await asyncio.to_thread(self._fetch_sync, url)
                if cache_ttl_seconds > 0:
                    await self._write_cache(cache_namespace, cache_key, payload)
                return payload

        task = asyncio.create_task(_runner())
        self._inflight[inflight_key] = task
        try:
            return await task
        finally:
            self._inflight.pop(inflight_key, None)

    def _fetch_sync(self, url: str) -> Any:
        request = Request(
            url,
            headers={
                "User-Agent": "binance-perpetual-rating-service/0.1",
                "Accept": "application/json",
            },
        )
        attempts = self._retry_attempts + 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                with urlopen(request, timeout=self._request_timeout, context=self._ssl_context) as response:
                    body = response.read().decode("utf-8")
                payload = json.loads(body)
                if isinstance(payload, dict) and "code" in payload and payload.get("code") not in (None, 200):
                    raise BinanceClientError(str(payload))
                return payload
            except HTTPError as exc:
                message = exc.read().decode("utf-8", errors="ignore")
                raise BinanceClientError(f"HTTP {exc.code}: {message}") from exc
            except URLError as exc:
                last_error = exc
                if attempt >= attempts - 1 or not self._is_retryable_network_error(exc):
                    raise BinanceClientError(f"Network error: {exc}") from exc
            except socket.timeout as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    raise BinanceClientError(f"Network timeout: {exc}") from exc
            except TimeoutError as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    raise BinanceClientError(f"Network timeout: {exc}") from exc
            if self._retry_backoff_seconds > 0:
                time.sleep(self._retry_backoff_seconds * (attempt + 1))
        raise BinanceClientError(f"Network error: {last_error}")

    async def _read_cache(self, namespace: str, cache_key: str, ttl_seconds: int) -> Any | None:
        path = self._cache_path(namespace, cache_key)
        latest = await self.store.latest(path)
        if latest is None:
            return None
        stamp = parse_ts(latest["ts"])
        if stamp < utc_now() - timedelta(seconds=ttl_seconds):
            return None
        return latest.get("payload")

    async def _write_cache(self, namespace: str, cache_key: str, payload: Any) -> None:
        path = self._cache_path(namespace, cache_key)
        await self.store.append(path, [{"ts": utc_now().isoformat(), "payload": payload}])

    def _cache_path(self, namespace: str, cache_key: str) -> Path:
        return self.config.storage.market_cache_dir / namespace / f"{cache_key}.jsonl"

    @staticmethod
    def _default_kline_cache_ttl(interval: str) -> int:
        # K 线缓存只用于同一轮分析中的短时间去重，不能长时间复用旧行情。
        return min(max(interval_to_seconds(interval) // 60, 3), 15)

    def _build_ssl_context(self) -> ssl.SSLContext:
        network = self.config.network
        if not network.ssl_verify:
            return ssl._create_unverified_context()

        ca_bundle = network.ca_bundle_path
        if ca_bundle:
            if not ca_bundle.exists():
                raise BinanceClientError(f"TLS CA bundle not found: {ca_bundle}")
            return ssl.create_default_context(cafile=str(ca_bundle))
        return ssl.create_default_context()

    @staticmethod
    def _is_retryable_network_error(exc: URLError) -> bool:
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return True
        if isinstance(reason, ssl.SSLError):
            text = str(reason).lower()
            return "timed out" in text or "handshake operation timed out" in text or "want read" in text
        text = str(reason).lower()
        return "timed out" in text or "temporary failure" in text or "connection reset" in text

    def _parse_kline_payload(self, payload: Any) -> list[Candle]:
        if not isinstance(payload, list):
            raise BinanceClientError("Unexpected kline payload")
        candles: list[Candle] = []
        for row in payload:
            candles.append(
                Candle(
                    open_time=parse_ts_from_millis(int(row[0])),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                    quote_volume=float(row[7]),
                )
            )
        return candles


def parse_ts_from_millis(value: int):
    return utc_now() if value < 0 else datetime.fromtimestamp(value / 1000, tz=timezone.utc)
