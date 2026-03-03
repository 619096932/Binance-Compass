from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import RiskMonitorConfig
from .domain import AnalysisSnapshot, MarketSnapshot, PositionRiskSnapshot, PositionSnapshot, position_unrealized_pnl_pct
from .timeutils import ensure_ts, parse_ts, utc_now


@dataclass(slots=True)
class RiskEngine:
    config: RiskMonitorConfig

    def evaluate(
        self,
        position: PositionSnapshot,
        market: MarketSnapshot | None,
        analysis: AnalysisSnapshot | None,
    ) -> PositionRiskSnapshot:
        factor_scores: dict[str, float] = {}
        metrics: dict[str, Any] = {}

        liq_buffer_pct = self._liquidation_buffer_pct(position, market)
        stop_buffer_pct = self._stop_buffer_pct(position, market, analysis)
        factor_scores["liquidation"] = self._buffer_risk(
            liq_buffer_pct,
            self.config.risk.liquidation_buffer_critical_pct,
            self.config.risk.liquidation_buffer_high_pct,
        )
        factor_scores["stop_loss"] = self._buffer_risk(
            stop_buffer_pct,
            self.config.risk.stop_buffer_critical_pct,
            self.config.risk.stop_buffer_high_pct,
        )
        factor_scores["depth"] = self._depth_risk(position, market)
        factor_scores["spread"] = self._spread_risk(market)
        factor_scores["basis"] = self._basis_risk(position, market)
        factor_scores["funding"] = self._funding_risk(position, market)
        factor_scores["impulse"] = self._impulse_risk(position, market)
        factor_scores["position_performance"] = self._position_performance_risk(position)
        factor_scores["analysis_conflict"] = self._analysis_conflict_risk(position, analysis)
        factor_scores["analysis_trend"] = self._analysis_trend_risk(position, analysis)
        factor_scores["margin_call"] = self._margin_call_risk(position)
        factor_scores["data_quality"] = self._data_quality_risk(market, analysis)

        risk_score = self._aggregate_score(factor_scores)
        risk_level = self._risk_level(risk_score)
        reasons = self._reasons_from_scores(factor_scores, position, market, analysis)

        metrics["liquidation_buffer_pct"] = _round_or_none(liq_buffer_pct, 4)
        metrics["stop_buffer_pct"] = _round_or_none(stop_buffer_pct, 4)
        if market is not None:
            metrics["spread_bps"] = round(market.spread_bps, 4)
            metrics["basis_bps"] = round(market.basis_bps, 4)
            metrics["mark_basis_bps"] = round(market.mark_basis_bps, 4)
            metrics["top5_imbalance"] = round(market.top5_imbalance, 4)
            metrics["mark_move_5s_pct"] = round(market.mark_move_5s_pct, 4)
            metrics["mark_move_15s_pct"] = round(market.mark_move_15s_pct, 4)
            metrics["aggressive_buy_share_10s"] = round(market.aggressive_buy_share_10s, 4)
            metrics["aggressive_sell_share_10s"] = round(market.aggressive_sell_share_10s, 4)
            metrics["volume_spike_ratio_10s"] = round(market.volume_spike_ratio_10s, 4)
            metrics["bid_depth_drop_ratio"] = round(market.bid_depth_drop_ratio, 4)
            metrics["ask_depth_drop_ratio"] = round(market.ask_depth_drop_ratio, 4)
            metrics["funding_rate"] = round(market.funding_rate, 8)
            metrics["mark_index_bps"] = round(_mark_index_bps(market), 4)
        if analysis is not None:
            metrics["rating_score"] = round(analysis.rating_score, 2)
            metrics["score_growth"] = round(analysis.score_growth, 2)
            metrics["score_mean"] = round(analysis.score_mean, 2)
            metrics["signal"] = analysis.signal
            metrics["signal_strength"] = round(analysis.signal_strength, 2)
            metrics["trend_htf"] = round(analysis.trend_htf, 6)
            metrics["trend_ltf"] = round(analysis.trend_ltf, 6)
            metrics["predict_surge"] = round(analysis.predict_surge, 2)
            metrics["predict_crash"] = round(analysis.predict_crash, 2)
            metrics["trade_bias"] = analysis.trade_bias
            metrics["analysis_context_status"] = analysis.context_status
            metrics["rating_status"] = analysis.rating_status
            metrics["prediction_status"] = analysis.prediction_status
            metrics["quality_issues"] = list(analysis.quality_issues)

        return PositionRiskSnapshot(
            symbol=position.symbol,
            position_side=position.position_side,
            position_amt=position.position_amt,
            notional=position.notional,
            mark_price=market.mark_price if market else position.mark_price,
            unrealized_pnl=position.unrealized_pnl,
            unrealized_pnl_pct=position_unrealized_pnl_pct(position),
            risk_score=risk_score,
            risk_level=risk_level,
            reasons=reasons,
            factor_scores=factor_scores,
            metrics=metrics,
            generated_at=ensure_ts(),
        )

    def summarize_account(
        self,
        positions: list[PositionSnapshot],
        risks: list[PositionRiskSnapshot],
        stream_status: dict[str, Any],
    ) -> dict[str, Any]:
        if not positions:
            return {
                "aggregate_risk_score": 0.0,
                "aggregate_risk_level": "LOW",
                "position_count": 0,
                "high_risk_positions": 0,
                "critical_positions": 0,
                "stream_status": stream_status,
                "generated_at": ensure_ts(),
            }

        notional_total = sum(abs(item.notional) for item in positions) or 1.0
        weighted_score = 0.0
        for risk in risks:
            position = next((item for item in positions if item.key == risk.key), None)
            if position is None:
                continue
            weighted_score += abs(position.notional) * risk.risk_score
        aggregate_risk_score = weighted_score / notional_total
        return {
            "aggregate_risk_score": round(aggregate_risk_score, 2),
            "aggregate_risk_level": self._risk_level(aggregate_risk_score),
            "position_count": len(positions),
            "high_risk_positions": sum(1 for item in risks if item.risk_level in {"HIGH", "CRITICAL"}),
            "critical_positions": sum(1 for item in risks if item.risk_level == "CRITICAL"),
            "max_position_risk": round(max((item.risk_score for item in risks), default=0.0), 2),
            "stream_status": stream_status,
            "generated_at": ensure_ts(),
        }

    def _risk_level(self, score: float) -> str:
        if score >= self.config.risk.critical_risk_threshold:
            return "CRITICAL"
        if score >= self.config.risk.high_risk_threshold:
            return "HIGH"
        if score >= 25.0:
            return "ELEVATED"
        return "LOW"

    def _aggregate_score(self, factor_scores: dict[str, float]) -> float:
        weighted = (
            0.20 * factor_scores["liquidation"]
            + 0.12 * factor_scores["stop_loss"]
            + 0.14 * factor_scores["depth"]
            + 0.08 * factor_scores["spread"]
            + 0.10 * factor_scores["basis"]
            + 0.06 * factor_scores["funding"]
            + 0.10 * factor_scores["impulse"]
            + 0.10 * factor_scores["position_performance"]
            + 0.08 * factor_scores["analysis_conflict"]
            + 0.08 * factor_scores["analysis_trend"]
            + 0.14 * factor_scores["margin_call"]
            + 0.08 * factor_scores["data_quality"]
        )
        max_factor = max(factor_scores.values(), default=0.0)
        active_factors = sum(1 for score in factor_scores.values() if score >= 45.0)
        score = weighted + 0.35 * max_factor + max(active_factors - 1, 0) * 4.0

        if factor_scores["margin_call"] >= 60.0:
            score = max(score, 88.0)
        if factor_scores["liquidation"] >= 85.0:
            score = max(score, 82.0)
        if factor_scores["stop_loss"] >= 85.0:
            score = max(score, 74.0)
        if factor_scores["depth"] >= 70.0 and factor_scores["impulse"] >= 30.0:
            score = max(score, 70.0)
        if factor_scores["basis"] >= 70.0 and factor_scores["depth"] >= 35.0:
            score = max(score, 62.0)
        if factor_scores["position_performance"] >= 72.0 and factor_scores["analysis_trend"] >= 45.0:
            score = max(score, 68.0)
        if factor_scores["analysis_conflict"] >= 50.0 and factor_scores["analysis_trend"] >= 45.0:
            score = max(score, 64.0)
        return min(100.0, score)

    @staticmethod
    def _liquidation_buffer_pct(position: PositionSnapshot, market: MarketSnapshot | None) -> float | None:
        mark_price = market.mark_price if market and market.mark_price > 0 else position.mark_price
        liquidation_price = position.liquidation_price
        if mark_price <= 0 or liquidation_price <= 0:
            return None
        if position.position_amt > 0:
            return ((mark_price - liquidation_price) / mark_price) * 100.0
        return ((liquidation_price - mark_price) / mark_price) * 100.0

    @staticmethod
    def _stop_buffer_pct(
        position: PositionSnapshot,
        market: MarketSnapshot | None,
        analysis: AnalysisSnapshot | None,
    ) -> float | None:
        if analysis is None or analysis.stop_loss_price_base is None:
            return None
        mark_price = market.mark_price if market and market.mark_price > 0 else position.mark_price
        stop_price = analysis.stop_loss_price_base
        if mark_price <= 0 or stop_price <= 0:
            return None
        if position.position_amt > 0:
            return ((mark_price - stop_price) / mark_price) * 100.0
        return ((stop_price - mark_price) / mark_price) * 100.0

    @staticmethod
    def _buffer_risk(buffer_pct: float | None, critical_pct: float, high_pct: float) -> float:
        if buffer_pct is None:
            return 0.0
        if buffer_pct <= 0:
            return 100.0
        if buffer_pct <= critical_pct:
            return min(100.0, 85.0 + ((critical_pct - buffer_pct) / max(critical_pct, 1e-6)) * 15.0)
        if buffer_pct <= high_pct:
            width = max(high_pct - critical_pct, 1e-6)
            return 55.0 + ((high_pct - buffer_pct) / width) * 30.0
        if buffer_pct <= high_pct * 2:
            return 20.0 + ((high_pct * 2 - buffer_pct) / max(high_pct, 1e-6)) * 20.0
        return 0.0

    @staticmethod
    def _depth_risk(position: PositionSnapshot, market: MarketSnapshot | None) -> float:
        if market is None:
            return 0.0
        exit_book_notional = market.top5_bid_notional if position.position_amt > 0 else market.top5_ask_notional
        position_notional = max(abs(position.notional), 1e-6)
        coverage_ratio = exit_book_notional / position_notional
        thin_book = 0.0
        if coverage_ratio < 2.5:
            thin_book = max((2.5 - coverage_ratio) / 2.5, 0.0) * 40.0
        if position.position_amt > 0:
            imbalance = max(-market.top5_imbalance, 0.0) * 55.0
            collapse = max(-market.bid_depth_drop_ratio, 0.0) * 90.0
            return min(100.0, imbalance + collapse + thin_book)
        imbalance = max(market.top5_imbalance, 0.0) * 55.0
        collapse = max(-market.ask_depth_drop_ratio, 0.0) * 90.0
        return min(100.0, imbalance + collapse + thin_book)

    def _spread_risk(self, market: MarketSnapshot | None) -> float:
        if market is None:
            return 0.0
        spread = market.spread_bps
        if spread <= self.config.risk.spread_warn_bps * 0.4:
            return 0.0
        if spread <= self.config.risk.spread_warn_bps:
            return 25.0 + (spread - self.config.risk.spread_warn_bps * 0.4) * 2.0
        if spread <= self.config.risk.spread_critical_bps:
            width = max(self.config.risk.spread_critical_bps - self.config.risk.spread_warn_bps, 1e-6)
            return 55.0 + ((spread - self.config.risk.spread_warn_bps) / width) * 35.0
        return 100.0

    def _basis_risk(self, position: PositionSnapshot, market: MarketSnapshot | None) -> float:
        if market is None:
            return 0.0
        mark_index_bps = _mark_index_bps(market)
        adverse_basis = 0.0
        if position.position_amt > 0:
            adverse_basis = max(-market.basis_bps, -market.mark_basis_bps, -mark_index_bps, 0.0)
        else:
            adverse_basis = max(market.basis_bps, market.mark_basis_bps, mark_index_bps, 0.0)
        if adverse_basis <= self.config.risk.basis_warn_bps * 0.35:
            return 0.0
        if adverse_basis <= self.config.risk.basis_warn_bps:
            return 25.0 + (adverse_basis - self.config.risk.basis_warn_bps * 0.35) * 1.4
        if adverse_basis <= self.config.risk.basis_critical_bps:
            width = max(self.config.risk.basis_critical_bps - self.config.risk.basis_warn_bps, 1e-6)
            return 55.0 + ((adverse_basis - self.config.risk.basis_warn_bps) / width) * 35.0
        return 100.0

    @staticmethod
    def _funding_risk(position: PositionSnapshot, market: MarketSnapshot | None) -> float:
        if market is None:
            return 0.0
        funding_bps = market.funding_rate * 10000.0
        adverse = max(funding_bps, 0.0) if position.position_amt > 0 else max(-funding_bps, 0.0)
        if adverse <= 3.0:
            return 0.0
        if adverse <= 10.0:
            return min(45.0, (adverse - 3.0) * 5.5)
        return min(100.0, 45.0 + (adverse - 10.0) * 3.0)

    def _position_performance_risk(self, position: PositionSnapshot) -> float:
        pnl_pct = position_unrealized_pnl_pct(position)
        if pnl_pct >= 0.0:
            return 0.0
        loss_pct = abs(pnl_pct)
        warn = self.config.risk.pnl_loss_warn_pct
        critical = self.config.risk.pnl_loss_critical_pct
        if loss_pct <= warn * 0.35:
            return 0.0
        if loss_pct <= warn:
            width = max(warn - warn * 0.35, 1e-6)
            return 18.0 + ((loss_pct - warn * 0.35) / width) * 26.0
        if loss_pct <= critical:
            width = max(critical - warn, 1e-6)
            return 46.0 + ((loss_pct - warn) / width) * 40.0
        return min(100.0, 86.0 + (loss_pct - critical) * 6.0)

    @staticmethod
    def _impulse_risk(position: PositionSnapshot, market: MarketSnapshot | None) -> float:
        if market is None:
            return 0.0
        if position.position_amt > 0:
            price_impulse = max(-market.mark_move_5s_pct, 0.0) * 35.0
            flow_pressure = max(market.aggressive_sell_share_10s - 0.55, 0.0) * 120.0
            volume_spike = max(market.volume_spike_ratio_10s - 1.8, 0.0) * 14.0
            depth_shock = max(-market.bid_depth_drop_ratio, 0.0) * 80.0
        else:
            price_impulse = max(market.mark_move_5s_pct, 0.0) * 35.0
            flow_pressure = max(market.aggressive_buy_share_10s - 0.55, 0.0) * 120.0
            volume_spike = max(market.volume_spike_ratio_10s - 1.8, 0.0) * 14.0
            depth_shock = max(-market.ask_depth_drop_ratio, 0.0) * 80.0
        return min(100.0, price_impulse + flow_pressure + volume_spike + depth_shock)

    @staticmethod
    def _analysis_conflict_risk(position: PositionSnapshot, analysis: AnalysisSnapshot | None) -> float:
        if analysis is None:
            return 0.0
        risk = 0.0
        is_long = position.position_amt > 0
        if is_long and analysis.signal == "short":
            risk += 30.0
        if not is_long and analysis.signal == "long":
            risk += 30.0
        if is_long and analysis.trade_bias == "short":
            risk += 35.0
        if not is_long and analysis.trade_bias == "long":
            risk += 35.0
        if is_long and analysis.market_regime_recommendation == "short":
            risk += 20.0
        if not is_long and analysis.market_regime_recommendation == "long":
            risk += 20.0
        if is_long:
            risk += max(analysis.predict_crash - analysis.predict_surge - 5.0, 0.0) * 1.6
        else:
            risk += max(analysis.predict_surge - analysis.predict_crash - 5.0, 0.0) * 1.6
        return min(100.0, risk)

    def _analysis_trend_risk(self, position: PositionSnapshot, analysis: AnalysisSnapshot | None) -> float:
        if analysis is None:
            return 0.0
        is_long = position.position_amt > 0
        favorable_htf = max(analysis.trend_htf, 0.0) if is_long else max(-analysis.trend_htf, 0.0)
        favorable_ltf = max(analysis.trend_ltf, 0.0) if is_long else max(-analysis.trend_ltf, 0.0)
        adverse_htf = max(-analysis.trend_htf, 0.0) if is_long else max(analysis.trend_htf, 0.0)
        adverse_ltf = max(-analysis.trend_ltf, 0.0) if is_long else max(analysis.trend_ltf, 0.0)

        adverse_risk = (
            adverse_htf * self.config.risk.trend_htf_adverse_scale
            + adverse_ltf * self.config.risk.trend_ltf_adverse_scale
        )
        support_floor_risk = (
            max(self.config.risk.trend_htf_support_floor - favorable_htf, 0.0)
            / max(self.config.risk.trend_htf_support_floor, 1e-6)
        ) * 18.0
        support_floor_risk += (
            max(self.config.risk.trend_ltf_support_floor - favorable_ltf, 0.0)
            / max(self.config.risk.trend_ltf_support_floor, 1e-6)
        ) * 14.0

        score_growth_loss = max(-analysis.score_growth, 0.0)
        score_growth_risk = _scaled_range_risk(
            score_growth_loss,
            self.config.risk.score_growth_warn,
            self.config.risk.score_growth_critical,
            low_weight=18.0,
            high_weight=30.0,
        )

        score_mean_gap = max(analysis.score_mean - analysis.rating_score, 0.0)
        score_mean_gap_risk = _scaled_range_risk(
            score_mean_gap,
            self.config.risk.score_mean_gap_warn,
            self.config.risk.score_mean_gap_critical,
            low_weight=16.0,
            high_weight=28.0,
        )

        rating_score_risk = _descending_range_risk(
            analysis.rating_score,
            self.config.risk.rating_score_warn,
            self.config.risk.rating_score_critical,
            low_weight=14.0,
            high_weight=26.0,
        )
        signal_strength_risk = _descending_range_risk(
            analysis.signal_strength,
            self.config.risk.signal_strength_warn,
            self.config.risk.signal_strength_critical,
            low_weight=10.0,
            high_weight=18.0,
        )

        total = (
            adverse_risk
            + support_floor_risk
            + score_growth_risk
            + score_mean_gap_risk
            + rating_score_risk
            + signal_strength_risk
        )
        return min(100.0, total)

    def _data_quality_risk(self, market: MarketSnapshot | None, analysis: AnalysisSnapshot | None) -> float:
        risk = 0.0
        if market is None:
            risk += self.config.risk.missing_market_penalty
        elif not market.last_market_event_ts:
            risk += self.config.risk.stale_market_penalty
        else:
            age_seconds = (utc_now() - parse_ts(market.last_market_event_ts)).total_seconds()
            if age_seconds >= self.config.streams.market_stale_after_secs:
                overflow = age_seconds - self.config.streams.market_stale_after_secs
                risk += min(45.0, self.config.risk.stale_market_penalty + overflow * 2.5)

        if analysis is None:
            return min(100.0, risk + self.config.risk.missing_analysis_penalty)

        if analysis.rating_status == "stale":
            risk += self.config.risk.stale_analysis_penalty
        elif analysis.rating_status in {"missing", "error"}:
            risk += self.config.risk.missing_analysis_penalty

        if analysis.prediction_status == "error":
            risk += self.config.risk.prediction_error_penalty
        elif analysis.prediction_status == "missing":
            risk += self.config.risk.missing_prediction_penalty

        if analysis.context_status == "missing":
            risk += 10.0
        elif analysis.context_status == "degraded":
            risk += 5.0

        return min(100.0, risk)

    def _margin_call_risk(self, position: PositionSnapshot) -> float:
        if not position.last_margin_call_at:
            return 0.0
        age_seconds = (utc_now() - parse_ts(position.last_margin_call_at)).total_seconds()
        if age_seconds <= 0:
            return 100.0
        if age_seconds <= self.config.risk.margin_call_active_secs:
            remaining = 1.0 - age_seconds / self.config.risk.margin_call_active_secs
            return min(100.0, 70.0 + remaining * 30.0)
        return 0.0

    def _reasons_from_scores(
        self,
        factor_scores: dict[str, float],
        position: PositionSnapshot,
        market: MarketSnapshot | None,
        analysis: AnalysisSnapshot | None,
    ) -> list[str]:
        reasons: list[str] = []
        if factor_scores["margin_call"] >= 60.0:
            _append_reason(reasons, "margin_call")
        if factor_scores["liquidation"] >= 55.0:
            _append_reason(reasons, "liq_proximity")
        if factor_scores["stop_loss"] >= 55.0:
            _append_reason(reasons, "stoploss_proximity")
        if factor_scores["depth"] >= 50.0:
            _append_reason(reasons, "depth_collapse")
        if factor_scores["spread"] >= 55.0:
            _append_reason(reasons, "spread_widening")
        if factor_scores["basis"] >= 55.0:
            _append_reason(reasons, "basis_dislocation")
        if factor_scores["funding"] >= 50.0:
            _append_reason(reasons, "funding_stress")
        if factor_scores["position_performance"] >= 45.0:
            _append_reason(reasons, "drawdown_pressure")
        if factor_scores["analysis_conflict"] >= 45.0:
            _append_reason(reasons, "analysis_conflict")
        if factor_scores["analysis_trend"] >= 45.0:
            _append_reason(reasons, "trend_deterioration")
        if factor_scores["impulse"] >= self.config.risk.flash_dump_alert_threshold:
            _append_reason(reasons, "flash_impulse")
        if factor_scores["data_quality"] >= 45.0:
            _append_reason(reasons, "context_degraded")
        if market is None:
            _append_reason(reasons, "market_data_missing")
        if analysis is None:
            _append_reason(reasons, "analysis_missing")
        else:
            if analysis.rating_status == "stale":
                _append_reason(reasons, "analysis_stale")
            if analysis.rating_status in {"missing", "error"}:
                _append_reason(reasons, "rating_missing")
            if analysis.prediction_status == "error":
                _append_reason(reasons, "prediction_error")
            if analysis.prediction_status == "missing":
                _append_reason(reasons, "prediction_missing")
        return reasons


def _round_or_none(value: float | None, digits: int) -> float | None:
    if value is None:
        return None
    return round(value, digits)


def _mark_index_bps(market: MarketSnapshot) -> float:
    if market.mark_price <= 0 or market.index_price <= 0:
        return 0.0
    return ((market.mark_price - market.index_price) / market.index_price) * 10000.0


def _append_reason(reasons: list[str], value: str) -> None:
    if value not in reasons:
        reasons.append(value)


def _scaled_range_risk(value: float, warn: float, critical: float, *, low_weight: float, high_weight: float) -> float:
    if value <= 0.0:
        return 0.0
    if value <= warn:
        return (value / max(warn, 1e-6)) * low_weight
    if value <= critical:
        return low_weight + ((value - warn) / max(critical - warn, 1e-6)) * high_weight
    return min(100.0, low_weight + high_weight + (value - critical) * 4.0)


def _descending_range_risk(value: float, warn: float, critical: float, *, low_weight: float, high_weight: float) -> float:
    if value >= warn:
        return 0.0
    if value >= critical:
        return ((warn - value) / max(warn - critical, 1e-6)) * low_weight
    return min(100.0, low_weight + ((critical - value) / max(critical, 1e-6)) * high_weight)
