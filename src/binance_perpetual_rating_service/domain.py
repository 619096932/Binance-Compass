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
    label_mode: str | None = None
    liquidity_bucket: str | None = None
    volatility_ref: float | None = None
    surge_trigger_pct: float | None = None
    crash_trigger_pct: float | None = None
    surge_trigger_price: float | None = None
    crash_trigger_price: float | None = None
    target_price_base: float | None = None
    target_price_stretch: float | None = None
    invalidation_price_base: float | None = None
    invalidation_price_stretch: float | None = None
    guidance_samples: int | None = None
    guidance_source: str | None = None
    guidance_confidence: str | None = None
    trade_bias: str | None = None
    trade_setup_valid: bool | None = None
    entry_trigger_price: float | None = None
    take_profit_price_base: float | None = None
    take_profit_price_stretch: float | None = None
    stop_loss_price_base: float | None = None
    stop_loss_price_hard: float | None = None
    risk_reward_base: float | None = None
    risk_reward_stretch: float | None = None
    trade_summary: str | None = None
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
        if self.label_mode:
            payload["label_mode"] = self.label_mode
        if self.liquidity_bucket:
            payload["liquidity_bucket"] = self.liquidity_bucket
        if self.volatility_ref is not None:
            payload["volatility_ref"] = round(self.volatility_ref, 8)
        if self.surge_trigger_pct is not None:
            payload["surge_trigger_pct"] = round(self.surge_trigger_pct, 4)
        if self.crash_trigger_pct is not None:
            payload["crash_trigger_pct"] = round(self.crash_trigger_pct, 4)
        if self.surge_trigger_price is not None:
            payload["surge_trigger_price"] = round(self.surge_trigger_price, 6)
        if self.crash_trigger_price is not None:
            payload["crash_trigger_price"] = round(self.crash_trigger_price, 6)
        if self.target_price_base is not None:
            payload["target_price_base"] = round(self.target_price_base, 6)
        if self.target_price_stretch is not None:
            payload["target_price_stretch"] = round(self.target_price_stretch, 6)
        if self.invalidation_price_base is not None:
            payload["invalidation_price_base"] = round(self.invalidation_price_base, 6)
        if self.invalidation_price_stretch is not None:
            payload["invalidation_price_stretch"] = round(self.invalidation_price_stretch, 6)
        if self.guidance_samples is not None:
            payload["guidance_samples"] = self.guidance_samples
        if self.guidance_source:
            payload["guidance_source"] = self.guidance_source
        if self.guidance_confidence:
            payload["guidance_confidence"] = self.guidance_confidence
        if self.trade_bias:
            payload["trade_bias"] = self.trade_bias
        if self.trade_setup_valid is not None:
            payload["trade_setup_valid"] = self.trade_setup_valid
        if self.entry_trigger_price is not None:
            payload["entry_trigger_price"] = round(self.entry_trigger_price, 6)
        if self.take_profit_price_base is not None:
            payload["take_profit_price_base"] = round(self.take_profit_price_base, 6)
        if self.take_profit_price_stretch is not None:
            payload["take_profit_price_stretch"] = round(self.take_profit_price_stretch, 6)
        if self.stop_loss_price_base is not None:
            payload["stop_loss_price_base"] = round(self.stop_loss_price_base, 6)
        if self.stop_loss_price_hard is not None:
            payload["stop_loss_price_hard"] = round(self.stop_loss_price_hard, 6)
        if self.risk_reward_base is not None:
            payload["risk_reward_base"] = round(self.risk_reward_base, 4)
        if self.risk_reward_stretch is not None:
            payload["risk_reward_stretch"] = round(self.risk_reward_stretch, 4)
        if self.trade_summary:
            payload["trade_summary"] = self.trade_summary
        return payload
