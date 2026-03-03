from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class BalanceSnapshot:
    asset: str
    balance: float
    cross_wallet_balance: float
    cross_unpnl: float
    available_balance: float
    max_withdraw_amount: float
    update_time: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PositionSnapshot:
    symbol: str
    position_side: str
    position_amt: float
    entry_price: float
    break_even_price: float
    mark_price: float
    liquidation_price: float
    unrealized_pnl: float
    margin_type: str
    isolated_wallet: float
    notional: float
    margin_asset: str
    initial_margin: float
    maint_margin: float
    position_initial_margin: float
    open_order_initial_margin: float
    leverage: float | None
    adl: int | None
    update_time: int
    last_margin_call_at: str | None = None

    @property
    def key(self) -> str:
        return position_key(self.symbol, self.position_side)

    @property
    def side(self) -> str:
        return "long" if self.position_amt > 0 else "short"

    @property
    def abs_notional(self) -> float:
        return abs(self.notional)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["unrealized_pnl_pct"] = round(position_unrealized_pnl_pct(self), 4)
        return payload


@dataclass(slots=True)
class MarketSnapshot:
    symbol: str
    mark_price: float = 0.0
    index_price: float = 0.0
    funding_rate: float = 0.0
    next_funding_time: int | None = None
    futures_bid: float = 0.0
    futures_ask: float = 0.0
    futures_bid_qty: float = 0.0
    futures_ask_qty: float = 0.0
    spot_bid: float = 0.0
    spot_ask: float = 0.0
    spot_bid_qty: float = 0.0
    spot_ask_qty: float = 0.0
    spot_quote_volume_24h: float = 0.0
    top5_bid_qty: float = 0.0
    top5_ask_qty: float = 0.0
    top5_bid_notional: float = 0.0
    top5_ask_notional: float = 0.0
    top5_imbalance: float = 0.0
    spread_bps: float = 0.0
    basis_bps: float = 0.0
    mark_basis_bps: float = 0.0
    mark_move_5s_pct: float = 0.0
    mark_move_15s_pct: float = 0.0
    aggressive_buy_share_10s: float = 0.0
    aggressive_sell_share_10s: float = 0.0
    trade_notional_10s: float = 0.0
    trade_notional_60s: float = 0.0
    volume_spike_ratio_10s: float = 1.0
    bid_depth_drop_ratio: float = 0.0
    ask_depth_drop_ratio: float = 0.0
    last_market_event_ts: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AnalysisSnapshot:
    symbol: str
    rating_score: float = 0.0
    score_growth: float = 0.0
    score_mean: float = 0.0
    signal: str = "neutral"
    signal_strength: float = 0.0
    trend_htf: float = 0.0
    trend_ltf: float = 0.0
    predict_surge: float = 0.0
    predict_crash: float = 0.0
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
    market_regime_status: str | None = None
    market_regime_recommendation: str | None = None
    market_regime_confidence: float | None = None
    context_status: str = "missing"
    rating_status: str = "missing"
    prediction_status: str = "missing"
    rating_generated_at: str | None = None
    prediction_generated_at: str | None = None
    prediction_error: str | None = None
    quality_issues: list[str] = field(default_factory=list)
    fetched_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PositionRiskSnapshot:
    symbol: str
    position_side: str
    position_amt: float
    notional: float
    mark_price: float
    unrealized_pnl: float
    unrealized_pnl_pct: float
    risk_score: float
    risk_level: str
    reasons: list[str] = field(default_factory=list)
    factor_scores: dict[str, float] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    generated_at: str | None = None

    @property
    def key(self) -> str:
        return position_key(self.symbol, self.position_side)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["risk_score"] = round(self.risk_score, 2)
        payload["unrealized_pnl_pct"] = round(self.unrealized_pnl_pct, 4)
        payload["factor_scores"] = {key: round(value, 2) for key, value in self.factor_scores.items()}
        return payload


def position_key(symbol: str, position_side: str) -> str:
    return f"{symbol.upper()}:{position_side.upper()}"


def position_unrealized_pnl_pct(position: PositionSnapshot) -> float:
    denominator = max(abs(position.notional), abs(position.entry_price * position.position_amt), 1e-8)
    return (position.unrealized_pnl / denominator) * 100.0
