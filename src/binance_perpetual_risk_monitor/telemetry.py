from __future__ import annotations

from collections import deque
from datetime import timedelta
from typing import Deque

from .timeutils import parse_ts, utc_now


class SymbolTelemetry:
    def __init__(self) -> None:
        self._mark_prices: Deque[tuple] = deque()
        self._trades: Deque[tuple] = deque()
        self._depth_samples: Deque[tuple] = deque()

    def record_mark_price(self, ts: str, mark_price: float) -> None:
        stamp = parse_ts(ts)
        self._mark_prices.append((stamp, mark_price))
        self._trim(stamp)

    def record_trade(self, ts: str, price: float, quantity: float, buyer_is_maker: bool) -> None:
        stamp = parse_ts(ts)
        notional = max(price * quantity, 0.0)
        aggressive_buy = notional if not buyer_is_maker else 0.0
        aggressive_sell = notional if buyer_is_maker else 0.0
        self._trades.append((stamp, notional, aggressive_buy, aggressive_sell))
        self._trim(stamp)

    def record_depth(self, ts: str, bid_sum: float, ask_sum: float) -> None:
        stamp = parse_ts(ts)
        self._depth_samples.append((stamp, max(bid_sum, 0.0), max(ask_sum, 0.0)))
        self._trim(stamp)

    def snapshot(self, now_ts: str | None = None) -> dict[str, float]:
        now = parse_ts(now_ts) if now_ts else utc_now()
        self._trim(now)
        move_5s = self._mark_move(now, timedelta(seconds=5))
        move_15s = self._mark_move(now, timedelta(seconds=15))
        total_10s, buy_10s, sell_10s = self._trade_window(now, timedelta(seconds=10))
        total_prev_60s, _, _ = self._trade_window(now - timedelta(seconds=10), timedelta(seconds=60))
        bid_drop_ratio, ask_drop_ratio = self._depth_drop_ratios(now, timedelta(seconds=8))
        aggressive_buy_share = buy_10s / total_10s if total_10s > 0 else 0.5
        aggressive_sell_share = sell_10s / total_10s if total_10s > 0 else 0.5
        history_span_secs = (now - self._trades[0][0]).total_seconds() if self._trades else 0.0
        if history_span_secs < 30.0 or total_prev_60s <= 0.0:
            volume_spike_ratio = 1.0
        else:
            baseline = max(total_prev_60s / 6.0, 1e-6)
            volume_spike_ratio = min(total_10s / baseline, 15.0) if baseline > 0 else 1.0
        return {
            "mark_move_5s_pct": move_5s,
            "mark_move_15s_pct": move_15s,
            "trade_notional_10s": total_10s,
            "trade_notional_60s": total_prev_60s,
            "aggressive_buy_share_10s": aggressive_buy_share,
            "aggressive_sell_share_10s": aggressive_sell_share,
            "volume_spike_ratio_10s": volume_spike_ratio,
            "bid_depth_drop_ratio": bid_drop_ratio,
            "ask_depth_drop_ratio": ask_drop_ratio,
        }

    def _trim(self, now) -> None:
        cutoff_prices = now - timedelta(minutes=2)
        cutoff_trades = now - timedelta(minutes=2)
        cutoff_depth = now - timedelta(minutes=2)
        while self._mark_prices and self._mark_prices[0][0] < cutoff_prices:
            self._mark_prices.popleft()
        while self._trades and self._trades[0][0] < cutoff_trades:
            self._trades.popleft()
        while self._depth_samples and self._depth_samples[0][0] < cutoff_depth:
            self._depth_samples.popleft()

    def _mark_move(self, now, window: timedelta) -> float:
        if len(self._mark_prices) < 2:
            return 0.0
        cutoff = now - window
        base_price = None
        last_price = self._mark_prices[-1][1]
        for stamp, price in self._mark_prices:
            if stamp >= cutoff:
                base_price = price
                break
        if base_price is None or base_price <= 0:
            return 0.0
        return ((last_price / base_price) - 1.0) * 100.0

    def _trade_window(self, end, window: timedelta) -> tuple[float, float, float]:
        start = end - window
        total = 0.0
        aggressive_buy = 0.0
        aggressive_sell = 0.0
        for stamp, notional, buy, sell in self._trades:
            if start <= stamp <= end:
                total += notional
                aggressive_buy += buy
                aggressive_sell += sell
        return total, aggressive_buy, aggressive_sell

    def _depth_drop_ratios(self, now, window: timedelta) -> tuple[float, float]:
        if len(self._depth_samples) < 2:
            return 0.0, 0.0
        cutoff = now - window
        recent = [item for item in self._depth_samples if item[0] >= cutoff]
        if len(recent) < 2:
            return 0.0, 0.0
        current_bid = recent[-1][1]
        current_ask = recent[-1][2]
        baseline_bids = [item[1] for item in recent[:-1] if item[1] > 0]
        baseline_asks = [item[2] for item in recent[:-1] if item[2] > 0]
        bid_drop = _drop_ratio(current_bid, baseline_bids)
        ask_drop = _drop_ratio(current_ask, baseline_asks)
        return bid_drop, ask_drop


def _drop_ratio(current: float, baseline_values: list[float]) -> float:
    if current <= 0 or not baseline_values:
        return 0.0
    baseline = max(sum(baseline_values) / len(baseline_values), max(baseline_values) * 0.65, 1e-6)
    return (current - baseline) / baseline
