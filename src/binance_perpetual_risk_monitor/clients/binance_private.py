from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import socket
import ssl
from typing import Any
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..config import BinanceSettings, NetworkSettings, StreamSettings
from ..domain import BalanceSnapshot, PositionSnapshot
from ..timeutils import to_millis


class BinanceRiskMonitorError(RuntimeError):
    pass


@dataclass(slots=True)
class BinancePrivateClient:
    binance: BinanceSettings
    network: NetworkSettings
    streams: StreamSettings
    _spot_symbols: set[str] | None = field(default=None, init=False, repr=False)
    _time_offset_ms: int = field(default=0, init=False, repr=False)
    _time_offset_ready: bool = field(default=False, init=False, repr=False)

    async def close(self) -> None:
        return None

    async def get_balances(self) -> list[BalanceSnapshot]:
        payload = await self._signed_request("GET", "/fapi/v3/balance")
        results: list[BalanceSnapshot] = []
        for item in payload:
            results.append(
                BalanceSnapshot(
                    asset=str(item.get("asset", "")),
                    balance=float(item.get("balance", 0.0) or 0.0),
                    cross_wallet_balance=float(item.get("crossWalletBalance", 0.0) or 0.0),
                    cross_unpnl=float(item.get("crossUnPnl", 0.0) or 0.0),
                    available_balance=float(item.get("availableBalance", 0.0) or 0.0),
                    max_withdraw_amount=float(item.get("maxWithdrawAmount", 0.0) or 0.0),
                    update_time=int(item.get("updateTime", 0) or 0),
                )
            )
        return results

    async def get_position_risk(self) -> list[PositionSnapshot]:
        payload = await self._signed_request("GET", "/fapi/v3/positionRisk")
        results: list[PositionSnapshot] = []
        for item in payload:
            position_amt = float(item.get("positionAmt", 0.0) or 0.0)
            position_side = _normalize_position_side(item.get("positionSide"), position_amt)
            if position_side is None:
                continue
            results.append(
                PositionSnapshot(
                    symbol=str(item.get("symbol", "")).upper(),
                    position_side=position_side,
                    position_amt=position_amt,
                    entry_price=float(item.get("entryPrice", 0.0) or 0.0),
                    break_even_price=float(item.get("breakEvenPrice", 0.0) or 0.0),
                    mark_price=float(item.get("markPrice", 0.0) or 0.0),
                    liquidation_price=float(item.get("liquidationPrice", 0.0) or 0.0),
                    unrealized_pnl=float(item.get("unRealizedProfit", 0.0) or 0.0),
                    margin_type=str(item.get("marginType", "cross")).lower(),
                    isolated_wallet=float(item.get("isolatedWallet", 0.0) or 0.0),
                    notional=float(item.get("notional", 0.0) or 0.0),
                    margin_asset=str(item.get("marginAsset", "USDT")),
                    initial_margin=float(item.get("initialMargin", 0.0) or 0.0),
                    maint_margin=float(item.get("maintMargin", 0.0) or 0.0),
                    position_initial_margin=float(item.get("positionInitialMargin", 0.0) or 0.0),
                    open_order_initial_margin=float(item.get("openOrderInitialMargin", 0.0) or 0.0),
                    leverage=_nullable_float(item.get("leverage")),
                    adl=_nullable_int(item.get("adl")),
                    update_time=int(item.get("updateTime", 0) or 0),
                )
            )
        return results

    async def start_user_stream(self) -> str:
        payload = await self._api_key_request("POST", "/fapi/v1/listenKey")
        listen_key = str(payload.get("listenKey", "")).strip()
        if not listen_key:
            raise BinanceRiskMonitorError("Binance futures listenKey is empty")
        return listen_key

    async def keepalive_user_stream(self, listen_key: str) -> None:
        await self._api_key_request("PUT", "/fapi/v1/listenKey", params={"listenKey": listen_key})

    async def close_user_stream(self, listen_key: str) -> None:
        await self._api_key_request("DELETE", "/fapi/v1/listenKey", params={"listenKey": listen_key})

    async def get_spot_symbols(self) -> set[str]:
        if self._spot_symbols is not None:
            return set(self._spot_symbols)
        payload = await self._request_json(
            self.binance.spot_rest_base_url,
            "GET",
            "/api/v3/exchangeInfo",
        )
        self._spot_symbols = {
            str(item.get("symbol", "")).upper()
            for item in payload.get("symbols", [])
            if item.get("status") == "TRADING"
        }
        return set(self._spot_symbols)

    def user_stream_url(self, listen_key: str) -> str:
        return f"{self.binance.futures_ws_base_url.rstrip('/')}/ws/{listen_key}"

    def futures_market_stream_url(self, symbols: list[str]) -> str:
        streams: list[str] = []
        for symbol in symbols:
            lower = symbol.lower()
            streams.append(f"{lower}@markPrice@1s")
            streams.append(f"{lower}@depth{self.streams.futures_depth_levels}@{self.streams.futures_depth_speed}")
            streams.append(f"{lower}@aggTrade")
        return _combined_stream_url(self.binance.futures_ws_base_url, streams)

    def spot_market_stream_url(self, symbols: list[str]) -> str:
        streams: list[str] = []
        for symbol in symbols:
            lower = symbol.lower()
            streams.append(f"{lower}@bookTicker")
            streams.append(f"{lower}@miniTicker")
        return _combined_stream_url(self.binance.spot_ws_base_url, streams)

    async def _signed_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        self._ensure_credentials()
        if not self._time_offset_ready:
            await self.sync_server_time()
        last_exc: Exception | None = None
        for attempt in range(self.network.retry_attempts + 1):
            query = dict(params or {})
            query["timestamp"] = to_millis() + self._time_offset_ms
            query["recvWindow"] = self.network.recv_window_ms
            query["signature"] = self._sign(query)
            try:
                return await self._request_json(self.binance.rest_base_url, method, path, params=query)
            except BinanceRiskMonitorError as exc:
                last_exc = exc
                if "-1021" in str(exc):
                    await self.sync_server_time(force=True)
                    continue
                if attempt >= self.network.retry_attempts:
                    break
        raise BinanceRiskMonitorError(f"Network error: {last_exc}") from last_exc

    async def _api_key_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        self._ensure_credentials()
        response = await self._request_with_retry(self.binance.rest_base_url, method, path, params=params)
        return response

    async def sync_server_time(self, *, force: bool = False) -> None:
        if self._time_offset_ready and not force:
            return
        payload = await self._request_json(self.binance.rest_base_url, "GET", "/fapi/v1/time")
        server_time = int(payload.get("serverTime", 0) or 0)
        if server_time <= 0:
            raise BinanceRiskMonitorError("Unable to sync Binance server time")
        self._time_offset_ms = server_time - to_millis()
        self._time_offset_ready = True

    async def _request_with_retry(
        self,
        base_url: str,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self.network.retry_attempts + 1):
            try:
                return await self._request_json(base_url, method, path, params=params)
            except BinanceRiskMonitorError as exc:
                last_exc = exc
                if attempt >= self.network.retry_attempts:
                    break
        raise BinanceRiskMonitorError(f"Network error: {last_exc}") from last_exc

    def _ensure_credentials(self) -> None:
        if self.binance.has_credentials:
            return
        raise BinanceRiskMonitorError(
            "Binance API credentials are required. Set BINANCE_FUTURES_API_KEY and BINANCE_FUTURES_API_SECRET."
        )

    def _sign(self, params: dict[str, Any]) -> str:
        query = urlencode([(key, value) for key, value in params.items() if value is not None], doseq=True)
        return hmac.new(
            self.binance.api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    async def _request_json(
        self,
        base_url: str,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        headers = {}
        if self.binance.api_key:
            headers["X-MBX-APIKEY"] = self.binance.api_key
        return await asyncio.to_thread(
            _sync_request_json,
            base_url,
            method,
            path,
            params,
            headers,
            self.network.request_timeout_seconds,
            self._http_ssl_context(),
        )

    def _http_ssl_context(self) -> ssl.SSLContext:
        return self.network.websocket_ssl_context()


def _normalize_position_side(raw: Any, position_amt: float) -> str | None:
    side = str(raw or "BOTH").upper()
    if side == "BOTH":
        if position_amt > 0:
            return "LONG"
        if position_amt < 0:
            return "SHORT"
        return "LONG"
    if side in {"LONG", "SHORT"}:
        return side
    return None


def _nullable_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _nullable_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _combined_stream_url(base: str, streams: list[str]) -> str:
    joined = "/".join(streams)
    return f"{base.rstrip('/')}/stream?streams={joined}"


def _sync_request_json(
    base_url: str,
    method: str,
    path: str,
    params: dict[str, Any] | None,
    headers: dict[str, str],
    timeout: int,
    ssl_context: ssl.SSLContext,
) -> Any:
    url = _build_url(base_url, path, params)
    request = Request(url, method=method, headers=headers)
    try:
        with urlopen(request, timeout=timeout, context=ssl_context) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise BinanceRiskMonitorError(f"HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, socket.timeout, ssl.SSLError) as exc:
        raise BinanceRiskMonitorError(str(exc)) from exc


def _build_url(base_url: str, path: str, params: dict[str, Any] | None) -> str:
    root = base_url.rstrip("/")
    final_path = path if path.startswith("/") else f"/{path}"
    url = f"{root}{final_path}"
    if not params:
        return url
    query = urlencode([(key, value) for key, value in params.items() if value is not None], doseq=True)
    return f"{url}?{query}"
