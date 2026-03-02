from __future__ import annotations

import math
from statistics import median
from typing import Iterable, Sequence

from ..domain import Candle, OpenInterestPoint


def clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def stddev(values: Sequence[float], ddof: int = 0) -> float:
    if not values:
        return 0.0
    if ddof >= len(values):
        return 0.0
    mu = mean(values)
    variance = sum((value - mu) ** 2 for value in values) / (len(values) - ddof)
    return math.sqrt(max(variance, 0.0))


def ema(values: Sequence[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return result


def realized_volatility(closes: Sequence[float]) -> float:
    returns = pct_changes(closes, 1)
    if not returns:
        return 0.0
    return stddev(returns, ddof=0) * math.sqrt(len(returns))


def pct_changes(values: Sequence[float], periods: int = 1) -> list[float]:
    result: list[float] = []
    for idx in range(periods, len(values)):
        prev = values[idx - periods]
        if prev == 0:
            result.append(0.0)
        else:
            result.append(values[idx] / prev - 1.0)
    return result


def latest_momentum(values: Sequence[float], periods: int = 5) -> float:
    if len(values) <= periods:
        return 0.0
    prev = values[-periods - 1]
    return 0.0 if prev == 0 else values[-1] / prev - 1.0


def atr_ratio(candles: Sequence[Candle], period: int = 14) -> float:
    if len(candles) < period + 1:
        return 0.0
    true_ranges: list[float] = []
    for idx, candle in enumerate(candles):
        if idx == 0:
            continue
        prev_close = candles[idx - 1].close
        true_range = max(
            candle.high - candle.low,
            abs(candle.high - prev_close),
            abs(candle.low - prev_close),
        )
        true_ranges.append(true_range)
    window = true_ranges[-period:]
    close_last = candles[-1].close
    if close_last == 0:
        return 0.0
    return mean(window) / close_last


def trend_strength(closes: Sequence[float], fast_period: int = 9, slow_period: int = 21) -> float:
    if len(closes) < slow_period:
        return 0.0
    fast = ema(closes, fast_period)[-1]
    slow = ema(closes, slow_period)[-1]
    return 0.0 if slow == 0 else (fast - slow) / abs(slow)


def volume_zscore(volumes: Sequence[float]) -> float:
    if len(volumes) < 2:
        return 0.0
    sigma = stddev(volumes, ddof=0)
    if sigma == 0:
        return 0.0
    return (volumes[-1] - mean(volumes)) / sigma


def latest_funding_rate(values: Sequence[float]) -> float:
    return values[-1] if values else 0.0


def oi_change_24h(points: Sequence[OpenInterestPoint]) -> float:
    if len(points) < 2:
        return 0.0
    latest = points[-1]
    baseline = points[0]
    target_ts = latest.timestamp.timestamp() - 24 * 60 * 60
    for point in points:
        if point.timestamp.timestamp() >= target_ts:
            baseline = point
            break
    if baseline.open_interest == 0:
        return 0.0
    return (latest.open_interest - baseline.open_interest) / abs(baseline.open_interest)


def rsi(closes: Sequence[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50.0
    gains: list[float] = []
    losses: list[float] = []
    for idx in range(1, len(closes)):
        delta = closes[idx] - closes[idx - 1]
        gains.append(max(delta, 0.0))
        losses.append(abs(min(delta, 0.0)))
    avg_gain = mean(gains[-period:])
    avg_loss = mean(losses[-period:])
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def macd(closes: Sequence[float]) -> tuple[float, float, float]:
    if len(closes) < 26:
        return 0.0, 0.0, 0.0
    ema_12 = ema(closes, 12)
    ema_26 = ema(closes, 26)
    macd_line = [fast - slow for fast, slow in zip(ema_12[-len(ema_26) :], ema_26)]
    signal = ema(macd_line, 9)
    return macd_line[-1], signal[-1], macd_line[-1] - signal[-1]


def bollinger_position(closes: Sequence[float], period: int = 20, std_multiplier: float = 2.0) -> float:
    if len(closes) < period:
        return 0.5
    window = closes[-period:]
    middle = mean(window)
    sigma = stddev(window, ddof=0)
    upper = middle + std_multiplier * sigma
    lower = middle - std_multiplier * sigma
    if upper == lower:
        return 0.5
    return clamp((closes[-1] - lower) / (upper - lower), 0.0, 1.0)


def recent_volatility(closes: Sequence[float], window: int) -> float:
    if len(closes) <= window:
        return 0.0
    returns = pct_changes(closes[-(window + 1) :], 1)
    return stddev(returns, ddof=0)


def volume_ratio(volumes: Sequence[float], window: int = 20) -> float:
    if len(volumes) < window:
        return 1.0
    avg = mean(volumes[-window:])
    if avg == 0:
        return 1.0
    return volumes[-1] / avg


def atr_value(candles: Sequence[Candle], period: int = 14) -> float:
    if len(candles) < period + 1:
        return 0.0
    true_ranges: list[float] = []
    for idx in range(1, len(candles)):
        candle = candles[idx]
        prev_close = candles[idx - 1].close
        true_range = max(
            candle.high - candle.low,
            abs(candle.high - prev_close),
            abs(candle.low - prev_close),
        )
        true_ranges.append(true_range)
    return mean(true_ranges[-period:])


def bollinger_snapshot(closes: Sequence[float], period: int = 20, std_multiplier: float = 2.0) -> dict[str, float | str]:
    if len(closes) < period:
        return {"p": 0.0, "m": 0.0, "u": 0.0, "l": 0.0, "bp": 0.5, "z": "unknown"}
    window = closes[-period:]
    middle = mean(window)
    sigma = stddev(window, ddof=0)
    upper = middle + std_multiplier * sigma
    lower = middle - std_multiplier * sigma
    position = bollinger_position(closes, period, std_multiplier)
    zone = "mid"
    if position >= 0.85:
        zone = "upper"
    elif position >= 0.6:
        zone = "mid_upper"
    elif position <= 0.15:
        zone = "lower"
    elif position <= 0.4:
        zone = "mid_lower"
    return {"p": closes[-1], "m": middle, "u": upper, "l": lower, "bp": position, "z": zone}


def score_to_centered_100(value: float, scale: float = 0.05) -> float:
    if scale == 0:
        return 50.0
    return clamp(50.0 + 50.0 * value / scale, 0.0, 100.0)


def median_value(values: Iterable[float]) -> float:
    cleaned = list(values)
    return median(cleaned) if cleaned else 0.0
