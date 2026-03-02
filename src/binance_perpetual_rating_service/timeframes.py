from __future__ import annotations

from datetime import timedelta


_INTERVAL_TO_MINUTES = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h": 120,
    "4h": 240,
    "6h": 360,
    "8h": 480,
    "12h": 720,
    "1d": 1440,
}


def interval_to_minutes(interval: str) -> int:
    if interval not in _INTERVAL_TO_MINUTES:
        raise ValueError(f"Unsupported interval: {interval}")
    return _INTERVAL_TO_MINUTES[interval]


def interval_to_timedelta(interval: str) -> timedelta:
    return timedelta(minutes=interval_to_minutes(interval))


def interval_to_seconds(interval: str) -> int:
    return interval_to_minutes(interval) * 60

