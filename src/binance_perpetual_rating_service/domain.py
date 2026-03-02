from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class Candle:
    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float


@dataclass(slots=True)
class OpenInterestPoint:
    timestamp: datetime
    open_interest: float


@dataclass(slots=True)
class AnalysisSignal:
    symbol: str
    realized_volatility: float
    atr_ratio: float
    trend_strength: float
    momentum_5: float
    volume_zscore: float
    oi_change_24h: float
    funding_rate_last: float
    entry_atr_ratio: float
    entry_trend_strength: float
    entry_momentum_5: float
    entry_volume_zscore: float
    trend_interval: str
    entry_interval: str
    quote_volume_24h: float
    bollinger_snapshots: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(slots=True)
class CoinScore:
    symbol: str
    score: float
    volatility_score: float
    trend_score: float
    liquidity_score: float
    diagnostics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "score": round(self.score, 4),
            "volatility_score": round(self.volatility_score, 6),
            "trend_score": round(self.trend_score, 6),
            "liquidity_score": round(self.liquidity_score, 6),
            "diagnostics": self.diagnostics,
        }


@dataclass(slots=True)
class MarketRegime:
    status: str
    status_label: str
    confidence: float
    strength_index: float
    breadth_index: float
    volatility_regime: str
    trade_recommendation: str
    recommendation_desc: str
    summary: str
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["confidence"] = round(self.confidence, 4)
        payload["strength_index"] = round(self.strength_index, 4)
        payload["breadth_index"] = round(self.breadth_index, 4)
        return payload


@dataclass(slots=True)
class PredictionResult:
    symbol: str
    interval: str
    surge_prob: float
    crash_prob: float
    risk_level: str
    rsi: float
    vol_breakout: float
    hist_confidence: int
    source: str
    model_profile: str
    status: str = "ok"
    error: str | None = None
    generated_at: str | None = None
    feature_open_time: str | None = None
    feature_close_time: str | None = None
    profile_trained_at: str | None = None
    profile_data_end_time: str | None = None
    profile_valid_until: str | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        payload = {
            "symbol": self.symbol,
            "interval": self.interval,
            "surge_prob": round(self.surge_prob, 2),
            "crash_prob": round(self.crash_prob, 2),
            "risk_level": self.risk_level,
            "rsi": round(self.rsi, 2),
            "vol_breakout": round(self.vol_breakout, 4),
            "hist_confidence": self.hist_confidence,
            "status": self.status,
        }
        if self.error:
            payload["error"] = self.error
        if self.generated_at:
            payload["generated_at"] = self.generated_at
        if self.feature_open_time:
            payload["feature_open_time"] = self.feature_open_time
        if self.feature_close_time:
            payload["feature_close_time"] = self.feature_close_time
        if self.profile_trained_at:
            payload["profile_trained_at"] = self.profile_trained_at
        if self.profile_data_end_time:
            payload["profile_data_end_time"] = self.profile_data_end_time
        if self.profile_valid_until:
            payload["profile_valid_until"] = self.profile_valid_until
        return payload
