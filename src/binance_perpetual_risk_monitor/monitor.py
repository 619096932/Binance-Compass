from __future__ import annotations

import asyncio
from collections import defaultdict
import contextlib
import json
from typing import Any

from .alerts import AlertDispatcher
from .clients import AnalysisClient, BinancePrivateClient, BinanceRiskMonitorError
from .config import RiskMonitorConfig
from .domain import MarketSnapshot, PositionRiskSnapshot, PositionSnapshot
from .event_streams import JsonlEventStream, LiveEventStream
from .risk_engine import RiskEngine
from .state import RiskState
from .storage import RiskJsonStore
from .telemetry import SymbolTelemetry
from .timeutils import ensure_ts, to_millis


class StreamRestart(RuntimeError):
    pass


class RiskMonitorService:
    def __init__(
        self,
        *,
        config: RiskMonitorConfig,
        state: RiskState,
        store: RiskJsonStore,
        event_stream: JsonlEventStream,
        dashboard_stream: LiveEventStream,
        alert_dispatcher: AlertDispatcher,
        risk_engine: RiskEngine,
        binance_client: BinancePrivateClient,
        analysis_client: AnalysisClient,
    ) -> None:
        self.config = config
        self.state = state
        self.store = store
        self.event_stream = event_stream
        self.dashboard_stream = dashboard_stream
        self.alert_dispatcher = alert_dispatcher
        self.risk_engine = risk_engine
        self.binance_client = binance_client
        self.analysis_client = analysis_client
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._market_tasks: dict[str, asyncio.Task[None]] = {}
        self._telemetry: dict[str, SymbolTelemetry] = defaultdict(SymbolTelemetry)
        self._running = False
        self._account_resync_event = asyncio.Event()
        self._analysis_refresh_event = asyncio.Event()
        self._resync_lock = asyncio.Lock()
        self._last_symbol_recompute_ms: dict[str, int] = {}
        self._listen_key: str | None = None

    @property
    def running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        await self._event("info", "持仓风险评估服务启动", category="system")
        self._spawn("bootstrap", self._bootstrap())
        self._spawn("user_stream", self._user_stream_loop())
        self._spawn("account_resync", self._account_resync_loop())
        self._spawn("analysis_refresh", self._analysis_refresh_loop())
        self._spawn("market_supervisor", self._market_supervisor_loop())
        self._spawn("dashboard_sampler", self._dashboard_sampling_loop())
        self._spawn("checkpoint", self._checkpoint_loop())
        self._spawn("cleanup", self._cleanup_loop())

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for task in list(self._market_tasks.values()):
            task.cancel()
        for task in list(self._tasks.values()):
            task.cancel()
        for task in list(self._market_tasks.values()) + list(self._tasks.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._market_tasks.clear()
        self._tasks.clear()
        if self._listen_key:
            with contextlib.suppress(Exception):
                await self.binance_client.close_user_stream(self._listen_key)
            self._listen_key = None
        await self.binance_client.close()
        await self.analysis_client.close()
        await self._event("info", "持仓风险评估服务已停止", category="system")

    def _spawn(self, name: str, coro) -> None:
        task = asyncio.create_task(self._guard_task(name, coro), name=f"risk-monitor:{name}")
        self._tasks[name] = task

    async def _guard_task(self, name: str, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._event(
                "error",
                f"{name} 任务异常退出: {exc}",
                category="system",
                meta={"task": name},
            )
            await self.state.update_stream_status(
                name,
                {
                    "status": "error",
                    "connected": False,
                    "last_error": str(exc),
                    "ts": ensure_ts(),
                },
            )
        finally:
            self._tasks.pop(name, None)

    async def _bootstrap(self) -> None:
        if not self.config.binance.has_credentials:
            await self.state.update_stream_status(
                "credentials",
                {
                    "status": "missing",
                    "connected": False,
                    "ts": ensure_ts(),
                },
            )
            await self.alert_dispatcher.emit_system_alert(
                level="CRITICAL",
                title="Binance API 凭证缺失",
                message="风险服务无法访问用户持仓。请配置 BINANCE_FUTURES_API_KEY 和 BINANCE_FUTURES_API_SECRET。",
                reason="credentials_missing",
                cooldown_key="credentials_missing",
            )
            return
        await self._resync_account_state("bootstrap")
        self._analysis_refresh_event.set()
        await self.state.collect_dashboard_sample(ts=ensure_ts())
        await self._publish_dashboard_snapshot(force=True)

    async def _user_stream_loop(self) -> None:
        while self._running:
            if not self.config.binance.has_credentials:
                await asyncio.sleep(15.0)
                continue
            keepalive_task: asyncio.Task[None] | None = None
            try:
                listen_key = await self.binance_client.start_user_stream()
                self._listen_key = listen_key
                await self.state.update_stream_status(
                    "user_stream",
                    {
                        "status": "connecting",
                        "connected": False,
                        "listen_key": listen_key[-8:],
                        "ts": ensure_ts(),
                    },
                )
                keepalive_task = asyncio.create_task(self._listen_key_keepalive_loop(listen_key))
                await self._consume_user_stream(listen_key)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.state.update_stream_status(
                    "user_stream",
                    {
                        "status": "error",
                        "connected": False,
                        "last_error": str(exc),
                        "ts": ensure_ts(),
                    },
                )
                await self._event(
                    "error",
                    f"用户数据流断开: {exc}",
                    category="stream",
                    meta={"stream": "user_stream"},
                )
                await asyncio.sleep(self.config.streams.reconnect_backoff_secs)
            finally:
                if keepalive_task is not None:
                    keepalive_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await keepalive_task
                if self._listen_key:
                    with contextlib.suppress(Exception):
                        await self.binance_client.close_user_stream(self._listen_key)
                    self._listen_key = None

    async def _consume_user_stream(self, listen_key: str) -> None:
        url = self.binance_client.user_stream_url(listen_key)
        async with self._connect_ws(url) as websocket:
            await self.state.update_stream_status(
                "user_stream",
                {
                    "status": "connected",
                    "connected": True,
                    "listen_key": listen_key[-8:],
                    "ts": ensure_ts(),
                },
            )
            await self._event(
                "info",
                "用户数据流已连接",
                category="stream",
                meta={"stream": "user_stream"},
            )
            async for payload in websocket:
                message = json.loads(payload)
                event_type = str(message.get("e", "")).strip()
                await self.state.update_stream_status(
                    "user_stream",
                    {
                        "status": "connected",
                        "connected": True,
                        "last_event": event_type or "unknown",
                        "last_event_ts": ensure_ts(),
                        "ts": ensure_ts(),
                    },
                )
                await self._handle_user_stream_event(message)

    async def _listen_key_keepalive_loop(self, listen_key: str) -> None:
        while self._running and self._listen_key == listen_key:
            await asyncio.sleep(self.config.streams.listen_key_keepalive_secs)
            try:
                await self.binance_client.keepalive_user_stream(listen_key)
                await self.state.update_stream_status(
                    "listen_key_keepalive",
                    {
                        "status": "ok",
                        "connected": True,
                        "last_keepalive_ts": ensure_ts(),
                        "ts": ensure_ts(),
                    },
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._event(
                    "error",
                    f"listenKey 保活失败: {exc}",
                    category="stream",
                    meta={"stream": "listen_key_keepalive"},
                )
                raise

    async def _handle_user_stream_event(self, message: dict[str, Any]) -> None:
        event_type = str(message.get("e", "")).strip()
        if event_type == "ACCOUNT_UPDATE":
            self._account_resync_event.set()
            return
        if event_type == "ORDER_TRADE_UPDATE":
            self._account_resync_event.set()
            return
        if event_type == "MARGIN_CALL":
            when_ts = ensure_ts()
            for item in message.get("p", []):
                symbol = str(item.get("s", "")).upper()
                position_side = str(item.get("ps", "BOTH") or "BOTH").upper()
                if not symbol:
                    continue
                normalized_side = position_side if position_side in {"LONG", "SHORT"} else "LONG"
                await self.state.mark_margin_call(symbol, normalized_side, when_ts)
            await self.alert_dispatcher.emit_system_alert(
                level="CRITICAL",
                title="Binance 触发保证金预警",
                message="账户收到 MARGIN_CALL 事件，相关仓位风险已立刻抬升。",
                reason="margin_call",
                cooldown_key="margin_call",
                meta={"symbols": [item.get("s") for item in message.get("p", [])]},
            )
            self._account_resync_event.set()
            return
        if event_type.lower() == "listenkeyexpired":
            await self.alert_dispatcher.emit_system_alert(
                level="WARN",
                title="用户数据流过期",
                message="Binance 用户数据流 listenKey 已过期，服务将自动重连。",
                reason="listen_key_expired",
                cooldown_key="listen_key_expired",
            )
            raise StreamRestart("listenKey expired")

    async def _account_resync_loop(self) -> None:
        while self._running:
            await self._account_resync_event.wait()
            self._account_resync_event.clear()
            await asyncio.sleep(0.4)
            while self._account_resync_event.is_set():
                self._account_resync_event.clear()
                await asyncio.sleep(0.2)
            await self._resync_account_state("stream_event")

    async def _resync_account_state(self, reason: str) -> None:
        async with self._resync_lock:
            try:
                previous = await self.state.all_context()
                previous_positions = {item.key: item for item in previous["positions"]}
                balances, positions = await asyncio.gather(
                    self.binance_client.get_balances(),
                    self.binance_client.get_position_risk(),
                )
                for position in positions:
                    prior = previous_positions.get(position.key)
                    if prior is not None and prior.last_margin_call_at:
                        position.last_margin_call_at = prior.last_margin_call_at
                await self.state.upsert_balances(balances)
                await self.state.upsert_positions(positions, replace=True)
                await self.state.update_stream_status(
                    "account_snapshot",
                    {
                        "status": "ok",
                        "connected": True,
                        "reason": reason,
                        "position_count": sum(1 for item in positions if abs(item.position_amt) > 0),
                        "ts": ensure_ts(),
                    },
                )
                await self._event(
                    "info",
                    f"账户快照同步完成: {sum(1 for item in positions if abs(item.position_amt) > 0)} 个持仓",
                    category="account",
                    meta={"reason": reason},
                )
                self._analysis_refresh_event.set()
                await self._recompute_all_risks()
                await self._write_latest_state_snapshots()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.state.update_stream_status(
                    "account_snapshot",
                    {
                        "status": "error",
                        "connected": False,
                        "last_error": str(exc),
                        "reason": reason,
                        "ts": ensure_ts(),
                    },
                )
                await self._event(
                    "error",
                    f"账户快照同步失败: {exc}",
                    category="account",
                    meta={"reason": reason},
                )

    async def _analysis_refresh_loop(self) -> None:
        while self._running:
            triggered = False
            try:
                await asyncio.wait_for(
                    self._analysis_refresh_event.wait(),
                    timeout=self.config.analysis.refresh_interval_secs,
                )
                triggered = True
            except asyncio.TimeoutError:
                triggered = False
            self._analysis_refresh_event.clear()
            await self._refresh_analysis("symbol_change" if triggered else "interval")

    async def _refresh_analysis(self, reason: str) -> None:
        symbols = await self.state.active_symbols()
        if not symbols:
            await self.state.set_analysis(regime=None, snapshots={}, fetched_at=ensure_ts())
            await self._recompute_all_risks()
            return
        try:
            regime, snapshots, fetched_at = await self.analysis_client.fetch_context(symbols)
            await self.state.set_analysis(regime=regime, snapshots=snapshots, fetched_at=fetched_at)
            await self.state.update_stream_status(
                "analysis",
                {
                    "status": "ok",
                    "connected": True,
                    "reason": reason,
                    "symbol_count": len(symbols),
                    "ts": ensure_ts(),
                },
            )
            await self._event(
                "info",
                f"分析器上下文刷新完成: {len(symbols)} 个持仓交易对",
                category="analysis",
                meta={"reason": reason, "symbol_count": len(symbols)},
            )
            await self._recompute_all_risks()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.state.update_stream_status(
                "analysis",
                {
                    "status": "error",
                    "connected": False,
                    "last_error": str(exc),
                    "reason": reason,
                    "ts": ensure_ts(),
                },
            )
            await self._event(
                "error",
                f"分析器上下文刷新失败: {exc}",
                category="analysis",
                meta={"reason": reason},
            )

    async def _market_supervisor_loop(self) -> None:
        futures_symbols: list[str] = []
        spot_symbols: list[str] = []
        while self._running:
            active_symbols = await self.state.active_symbols()
            if active_symbols != futures_symbols or self._task_dead("futures_market"):
                futures_symbols = list(active_symbols)
                await self._restart_market_stream("futures_market", futures_symbols, self._run_futures_market_stream)
            try:
                spot_available = await self.binance_client.get_spot_symbols() if active_symbols else set()
            except Exception as exc:
                spot_available = set()
                await self._event(
                    "warn",
                    f"加载现货交易对列表失败: {exc}",
                    category="market",
                    meta={"stream": "spot_symbols"},
                )
            next_spot_symbols = [symbol for symbol in active_symbols if symbol in spot_available]
            if next_spot_symbols != spot_symbols or self._task_dead("spot_market"):
                spot_symbols = list(next_spot_symbols)
                await self._restart_market_stream("spot_market", spot_symbols, self._run_spot_market_stream)
            await self.state.update_stream_status(
                "market_supervisor",
                {
                    "status": "ok",
                    "connected": True,
                    "futures_symbols": futures_symbols,
                    "spot_symbols": spot_symbols,
                    "ts": ensure_ts(),
                },
            )
            await asyncio.sleep(self.config.streams.market_symbol_refresh_secs)

    async def _restart_market_stream(self, name: str, symbols: list[str], runner) -> None:
        task = self._market_tasks.get(name)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
            self._market_tasks.pop(name, None)
        if not symbols:
            await self.state.update_stream_status(
                name,
                {
                    "status": "idle",
                    "connected": False,
                    "symbols": [],
                    "ts": ensure_ts(),
                },
            )
            return
        self._market_tasks[name] = asyncio.create_task(
            self._guard_market_stream(name, symbols, runner),
            name=f"risk-monitor:{name}",
        )

    async def _guard_market_stream(self, name: str, symbols: list[str], runner) -> None:
        try:
            await runner(symbols)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.state.update_stream_status(
                name,
                {
                    "status": "error",
                    "connected": False,
                    "symbols": symbols,
                    "last_error": str(exc),
                    "ts": ensure_ts(),
                },
            )
            await self._event(
                "error",
                f"{name} 断开: {exc}",
                category="market",
                meta={"stream": name, "symbols": symbols},
            )
        finally:
            self._market_tasks.pop(name, None)

    def _task_dead(self, name: str) -> bool:
        task = self._market_tasks.get(name)
        return task is None or task.done()

    async def _run_futures_market_stream(self, symbols: list[str]) -> None:
        url = self.binance_client.futures_market_stream_url(symbols)
        async with self._connect_ws(url) as websocket:
            await self.state.update_stream_status(
                "futures_market",
                {
                    "status": "connected",
                    "connected": True,
                    "symbols": symbols,
                    "ts": ensure_ts(),
                },
            )
            await self._event(
                "info",
                f"Futures 行情流已连接: {len(symbols)} 个交易对",
                category="market",
                meta={"stream": "futures_market", "symbols": symbols},
            )
            async for payload in websocket:
                message = json.loads(payload)
                data = message.get("data", message)
                event_type = str(data.get("e", "")).strip()
                symbol = str(data.get("s", "")).upper()
                if not symbol:
                    continue
                if event_type == "markPriceUpdate":
                    event_ts = ensure_ts()
                    mark_price = float(data.get("p", 0.0) or 0.0)
                    self._telemetry[symbol].record_mark_price(event_ts, mark_price)
                    await self._apply_market_patch(
                        symbol,
                        {
                            "mark_price": mark_price,
                            "index_price": float(data.get("i", 0.0) or 0.0),
                            "funding_rate": float(data.get("r", 0.0) or 0.0),
                            "next_funding_time": int(data.get("T", 0) or 0) or None,
                            "last_market_event_ts": event_ts,
                        },
                    )
                    await self._recompute_symbol_throttled(symbol)
                elif event_type == "depthUpdate":
                    event_ts = ensure_ts()
                    bids = data.get("b", [])
                    asks = data.get("a", [])
                    bid_price, bid_qty = _first_level(bids)
                    ask_price, ask_qty = _first_level(asks)
                    top5_bid_qty = sum(float(level[1]) for level in bids[:5])
                    top5_ask_qty = sum(float(level[1]) for level in asks[:5])
                    top5_bid_notional = sum(float(level[0]) * float(level[1]) for level in bids[:5])
                    top5_ask_notional = sum(float(level[0]) * float(level[1]) for level in asks[:5])
                    telemetry = self._telemetry[symbol]
                    telemetry.record_depth(event_ts, top5_bid_qty, top5_ask_qty)
                    telemetry_snapshot = telemetry.snapshot(event_ts)
                    total_qty = top5_bid_qty + top5_ask_qty
                    await self._apply_market_patch(
                        symbol,
                        {
                            "futures_bid": bid_price,
                            "futures_ask": ask_price,
                            "futures_bid_qty": bid_qty,
                            "futures_ask_qty": ask_qty,
                            "top5_bid_qty": top5_bid_qty,
                            "top5_ask_qty": top5_ask_qty,
                            "top5_bid_notional": top5_bid_notional,
                            "top5_ask_notional": top5_ask_notional,
                            "top5_imbalance": ((top5_bid_qty - top5_ask_qty) / total_qty) if total_qty > 0 else 0.0,
                            "bid_depth_drop_ratio": telemetry_snapshot["bid_depth_drop_ratio"],
                            "ask_depth_drop_ratio": telemetry_snapshot["ask_depth_drop_ratio"],
                            "last_market_event_ts": event_ts,
                        },
                    )
                    await self._recompute_symbol_throttled(symbol)
                elif event_type == "aggTrade":
                    event_ts = ensure_ts()
                    price = float(data.get("p", 0.0) or 0.0)
                    quantity = float(data.get("q", 0.0) or 0.0)
                    is_buyer_maker = bool(data.get("m", False))
                    telemetry = self._telemetry[symbol]
                    telemetry.record_trade(event_ts, price, quantity, buyer_is_maker=is_buyer_maker)
                    telemetry_snapshot = telemetry.snapshot(event_ts)
                    await self._apply_market_patch(
                        symbol,
                        {
                            "trade_notional_10s": telemetry_snapshot["trade_notional_10s"],
                            "trade_notional_60s": telemetry_snapshot["trade_notional_60s"],
                            "aggressive_buy_share_10s": telemetry_snapshot["aggressive_buy_share_10s"],
                            "aggressive_sell_share_10s": telemetry_snapshot["aggressive_sell_share_10s"],
                            "volume_spike_ratio_10s": telemetry_snapshot["volume_spike_ratio_10s"],
                            "last_market_event_ts": event_ts,
                        },
                    )
                    await self._recompute_symbol_throttled(symbol)

    async def _run_spot_market_stream(self, symbols: list[str]) -> None:
        url = self.binance_client.spot_market_stream_url(symbols)
        async with self._connect_ws(url) as websocket:
            await self.state.update_stream_status(
                "spot_market",
                {
                    "status": "connected",
                    "connected": True,
                    "symbols": symbols,
                    "ts": ensure_ts(),
                },
            )
            await self._event(
                "info",
                f"Spot 行情流已连接: {len(symbols)} 个交易对",
                category="market",
                meta={"stream": "spot_market", "symbols": symbols},
            )
            async for payload in websocket:
                message = json.loads(payload)
                data = message.get("data", message)
                symbol = str(data.get("s", "")).upper()
                event_type = str(data.get("e", "")).strip()
                if not symbol:
                    continue
                if event_type == "24hrMiniTicker":
                    await self._apply_market_patch(
                        symbol,
                        {
                            "spot_quote_volume_24h": float(data.get("q", 0.0) or 0.0),
                            "last_market_event_ts": ensure_ts(),
                        },
                    )
                else:
                    await self._apply_market_patch(
                        symbol,
                        {
                            "spot_bid": float(data.get("b", 0.0) or 0.0),
                            "spot_ask": float(data.get("a", 0.0) or 0.0),
                            "spot_bid_qty": float(data.get("B", 0.0) or 0.0),
                            "spot_ask_qty": float(data.get("A", 0.0) or 0.0),
                            "last_market_event_ts": ensure_ts(),
                        },
                    )
                    await self._recompute_symbol_throttled(symbol)

    async def _recompute_symbol_throttled(self, symbol: str) -> None:
        now_ms = to_millis()
        previous_ms = self._last_symbol_recompute_ms.get(symbol, 0)
        if now_ms - previous_ms < self.config.streams.symbol_recompute_min_interval_ms:
            return
        self._last_symbol_recompute_ms[symbol] = now_ms
        await self._recompute_symbol(symbol)

    async def _recompute_symbol(self, symbol: str) -> None:
        context = await self.state.all_context()
        positions = [item for item in context["positions"] if item.symbol == symbol]
        if not positions:
            await self._recompute_all_risks()
            return
        analysis = context["analysis"].get(symbol)
        market = context["market"].get(symbol)
        current_risks = dict(context["position_risks"])
        updated: list[PositionRiskSnapshot] = []
        for position in positions:
            raw_risk = self.risk_engine.evaluate(position, market, analysis)
            risk = self._stabilize_risk_snapshot(
                position=position,
                market=market,
                analysis=analysis,
                current=raw_risk,
                previous=current_risks.get(position.key),
            )
            updated.append(risk)
            current_risks[risk.key] = risk
        all_risks = [current_risks[position.key] for position in context["positions"] if position.key in current_risks]
        summary = self.risk_engine.summarize_account(context["positions"], all_risks, context["stream_status"])
        await self.state.upsert_position_risks(updated, summary)
        await self.state.collect_dashboard_sample(ts=ensure_ts())
        for risk in updated:
            await self.alert_dispatcher.evaluate_position_risk(risk)

    async def _recompute_all_risks(self) -> None:
        context = await self.state.all_context()
        positions: list[PositionSnapshot] = context["positions"]
        risks: list[PositionRiskSnapshot] = []
        for position in positions:
            raw_risk = self.risk_engine.evaluate(
                position,
                context["market"].get(position.symbol),
                context["analysis"].get(position.symbol),
            )
            risk = self._stabilize_risk_snapshot(
                position=position,
                market=context["market"].get(position.symbol),
                analysis=context["analysis"].get(position.symbol),
                current=raw_risk,
                previous=context["position_risks"].get(position.key),
            )
            risks.append(risk)
        summary = self.risk_engine.summarize_account(positions, risks, context["stream_status"])
        await self.state.upsert_position_risks(risks, summary)
        await self.state.collect_dashboard_sample(ts=ensure_ts())
        if not positions:
            await self._publish_dashboard_snapshot(force=True)
        for risk in risks:
            await self.alert_dispatcher.evaluate_position_risk(risk)

    async def _dashboard_sampling_loop(self) -> None:
        interval = max(self.config.streams.dashboard_emit_interval_secs, 5)
        while self._running:
            await asyncio.sleep(interval)
            await self._publish_dashboard_snapshot()

    async def _publish_dashboard_snapshot(self, *, force: bool = False) -> None:
        payload = await self.state.flush_dashboard_snapshot(ts=ensure_ts())
        await self.dashboard_stream.emit(payload)

    async def _apply_market_patch(self, symbol: str, patch: dict[str, Any]) -> None:
        current = await self.state.market_view(symbol)
        merged = current.to_dict() if current is not None else MarketSnapshot(symbol=symbol).to_dict()
        merged.update(patch)
        telemetry_snapshot = self._telemetry[symbol].snapshot()
        merged.update(telemetry_snapshot)
        merged["spread_bps"] = _spread_bps(merged.get("futures_bid", 0.0), merged.get("futures_ask", 0.0))
        merged["basis_bps"] = _basis_bps(
            merged.get("futures_bid", 0.0),
            merged.get("futures_ask", 0.0),
            merged.get("spot_bid", 0.0),
            merged.get("spot_ask", 0.0),
        )
        merged["mark_basis_bps"] = _mark_basis_bps(
            merged.get("mark_price", 0.0),
            merged.get("spot_bid", 0.0),
            merged.get("spot_ask", 0.0),
        )
        await self.state.update_market(symbol, merged)

    def _stabilize_risk_snapshot(
        self,
        *,
        position: PositionSnapshot,
        market: MarketSnapshot | None,
        analysis: Any,
        current: PositionRiskSnapshot,
        previous: PositionRiskSnapshot | None,
    ) -> PositionRiskSnapshot:
        if previous is None:
            return current
        smoothed_scores: dict[str, float] = {}
        for key, current_value in current.factor_scores.items():
            previous_value = float(previous.factor_scores.get(key, current_value))
            delta = current_value - previous_value
            if abs(delta) < self.config.risk.factor_deadband:
                smoothed_scores[key] = previous_value
                continue
            alpha = (
                self.config.risk.factor_rise_alpha
                if current_value >= previous_value
                else self.config.risk.factor_decay_alpha
            )
            smoothed_scores[key] = previous_value + delta * alpha
        current.factor_scores = smoothed_scores
        raw_score = self.risk_engine._aggregate_score(smoothed_scores)
        current.risk_score = _smooth_score(
            previous_score=previous.risk_score,
            raw_score=raw_score,
            rise_alpha=self.config.risk.score_rise_alpha,
            decay_alpha=self.config.risk.score_decay_alpha,
            deadband=self.config.risk.score_deadband,
            max_step_up=self.config.risk.score_step_up_max,
            max_step_down=self.config.risk.score_step_down_max,
        )
        current.risk_level = _stabilize_risk_level(
            score=current.risk_score,
            previous_level=previous.risk_level,
            high_threshold=self.config.risk.high_risk_threshold,
            critical_threshold=self.config.risk.critical_risk_threshold,
            hysteresis_margin=self.config.risk.level_hysteresis_margin,
        )
        current.reasons = self.risk_engine._reasons_from_scores(smoothed_scores, position, market, analysis)
        return current

    async def _checkpoint_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self.config.storage.checkpoint_interval_secs)
            await self._write_latest_state_snapshots()

    async def _cleanup_loop(self) -> None:
        while self._running:
            await asyncio.sleep(max(self.config.storage.cleanup_interval_mins, 1) * 60)
            await self.store.sweep(self.config.storage.data_root)
            await self._event("info", "已完成风险服务 JSONL 过期清理", category="storage")

    async def _event(
        self,
        level: str,
        message: str,
        *,
        category: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        await self.event_stream.emit(
            {
                "level": level,
                "category": category,
                "message": message,
                "meta": meta or {},
                "ts": ensure_ts(),
            }
        )

    @contextlib.asynccontextmanager
    async def _connect_ws(self, url: str):
        try:
            import websockets
        except ImportError as exc:
            raise RuntimeError("Missing dependency: websockets") from exc
        async with websockets.connect(
            url,
            ssl=self.config.network.websocket_ssl_context(),
            ping_interval=20,
            ping_timeout=20,
            max_queue=512,
            open_timeout=self.config.network.request_timeout_seconds,
            close_timeout=5,
        ) as websocket:
            yield websocket

    async def _write_latest_state_snapshots(self) -> None:
        ts = ensure_ts()
        await self.store.write_json(
            self.config.storage.latest_positions_path,
            {"ts": ts, "items": await self.state.positions_view()},
        )
        await self.store.write_json(
            self.config.storage.latest_account_path,
            {"ts": ts, "data": await self.state.account_view()},
        )
        await self.store.write_json(
            self.config.storage.latest_metrics_path,
            {"ts": ts, "data": await self.state.metrics_view()},
        )


def _first_level(levels: list[list[str]] | list[tuple[str, str]]) -> tuple[float, float]:
    if not levels:
        return 0.0, 0.0
    first = levels[0]
    return float(first[0]), float(first[1])


def _spread_bps(bid: float, ask: float) -> float:
    if bid <= 0 or ask <= 0 or ask < bid:
        return 0.0
    mid = (bid + ask) / 2.0
    if mid <= 0:
        return 0.0
    return ((ask - bid) / mid) * 10000.0


def _basis_bps(futures_bid: float, futures_ask: float, spot_bid: float, spot_ask: float) -> float:
    if min(futures_bid, futures_ask, spot_bid, spot_ask) <= 0:
        return 0.0
    futures_mid = (futures_bid + futures_ask) / 2.0
    spot_mid = (spot_bid + spot_ask) / 2.0
    if spot_mid <= 0:
        return 0.0
    return ((futures_mid - spot_mid) / spot_mid) * 10000.0


def _mark_basis_bps(mark_price: float, spot_bid: float, spot_ask: float) -> float:
    if min(mark_price, spot_bid, spot_ask) <= 0:
        return 0.0
    spot_mid = (spot_bid + spot_ask) / 2.0
    if spot_mid <= 0:
        return 0.0
    return ((mark_price - spot_mid) / spot_mid) * 10000.0


def _smooth_score(
    *,
    previous_score: float,
    raw_score: float,
    rise_alpha: float,
    decay_alpha: float,
    deadband: float,
    max_step_up: float,
    max_step_down: float,
) -> float:
    delta = raw_score - previous_score
    if abs(delta) < deadband:
        return previous_score
    alpha = rise_alpha if delta >= 0 else decay_alpha
    candidate = previous_score + delta * alpha
    limited_delta = candidate - previous_score
    limited_delta = min(limited_delta, max_step_up)
    limited_delta = max(limited_delta, -max_step_down)
    return max(0.0, min(100.0, previous_score + limited_delta))


def _stabilize_risk_level(
    *,
    score: float,
    previous_level: str,
    high_threshold: float,
    critical_threshold: float,
    hysteresis_margin: float,
) -> str:
    previous = str(previous_level or "").upper()
    if score >= critical_threshold:
        return "CRITICAL"
    if score >= high_threshold:
        return "HIGH"

    if previous == "CRITICAL" and score >= critical_threshold - hysteresis_margin:
        return "CRITICAL"
    if previous == "HIGH" and score >= high_threshold - hysteresis_margin:
        return "HIGH"
    if score >= 25.0:
        return "ELEVATED"
    if previous == "ELEVATED" and score >= 25.0 - hysteresis_margin:
        return "ELEVATED"
    return "LOW"
