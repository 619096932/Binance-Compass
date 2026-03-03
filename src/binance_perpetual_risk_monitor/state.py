from __future__ import annotations

import asyncio
from collections import deque
from copy import deepcopy
from datetime import timedelta
from typing import Any

from .domain import (
    AnalysisSnapshot,
    BalanceSnapshot,
    MarketSnapshot,
    PositionRiskSnapshot,
    PositionSnapshot,
    position_key,
    position_unrealized_pnl_pct,
)
from .timeutils import ensure_ts, parse_ts, utc_now


class RiskState:
    def __init__(self, history_limit: int = 180, dashboard_average_window_secs: int = 600) -> None:
        self._lock = asyncio.Lock()
        self._balances: dict[str, BalanceSnapshot] = {}
        self._positions: dict[str, PositionSnapshot] = {}
        self._market: dict[str, MarketSnapshot] = {}
        self._analysis: dict[str, AnalysisSnapshot] = {}
        self._position_risks: dict[str, PositionRiskSnapshot] = {}
        self._account_summary: dict[str, Any] = {}
        self._stream_status: dict[str, dict[str, Any]] = {}
        self._market_regime: dict[str, Any] | None = None
        self._last_analysis_refresh: str | None = None
        self._history_limit = max(int(history_limit), 30)
        self._dashboard_average_window = timedelta(seconds=max(int(dashboard_average_window_secs), 60))
        self._account_curve: deque[dict[str, Any]] = deque(maxlen=self._history_limit)
        self._position_risk_history: dict[str, deque[dict[str, Any]]] = {}
        self._dashboard_summary: dict[str, Any] = {}
        self._dashboard_position_overrides: dict[str, dict[str, Any]] = {}
        self._dashboard_account_bucket: dict[str, float | int | str | None] = self._new_account_bucket()
        self._dashboard_position_buckets: dict[str, dict[str, float | int | str | None]] = {}

    async def replace_bootstrap(
        self,
        *,
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
    ) -> None:
        async with self._lock:
            self._balances = {item.asset: item for item in balances}
            self._positions = {item.key: item for item in positions if abs(item.position_amt) > 0}

    async def upsert_balances(self, balances: list[BalanceSnapshot]) -> None:
        async with self._lock:
            for balance in balances:
                self._balances[balance.asset] = balance

    async def upsert_positions(self, positions: list[PositionSnapshot], *, replace: bool = False) -> None:
        async with self._lock:
            if replace:
                self._positions = {}
            for position in positions:
                key = position.key
                if abs(position.position_amt) <= 0:
                    self._positions.pop(key, None)
                    self._position_risks.pop(key, None)
                    self._position_risk_history.pop(key, None)
                else:
                    self._positions[key] = position
            self._prune_closed_position_state_locked()

    async def mark_margin_call(self, symbol: str, position_side: str, when_ts: str) -> None:
        async with self._lock:
            key = position_key(symbol, position_side)
            current = self._positions.get(key)
            if current is not None:
                current.last_margin_call_at = when_ts

    async def update_market(self, symbol: str, patch: dict[str, Any]) -> None:
        async with self._lock:
            current = self._market.get(symbol)
            if current is None:
                current = MarketSnapshot(symbol=symbol)
                self._market[symbol] = current
            for key, value in patch.items():
                if hasattr(current, key):
                    setattr(current, key, value)

    async def set_analysis(
        self,
        *,
        regime: dict[str, Any] | None,
        snapshots: dict[str, AnalysisSnapshot],
        fetched_at: str,
    ) -> None:
        async with self._lock:
            self._analysis = dict(snapshots)
            self._market_regime = deepcopy(regime) if regime is not None else None
            self._last_analysis_refresh = fetched_at

    async def upsert_position_risks(self, risks: list[PositionRiskSnapshot], account_summary: dict[str, Any]) -> None:
        async with self._lock:
            for risk in risks:
                self._position_risks[risk.key] = risk
            self._account_summary = deepcopy(account_summary)
            self._prune_closed_position_state_locked()

    async def update_stream_status(self, stream_name: str, payload: dict[str, Any]) -> None:
        async with self._lock:
            self._stream_status[stream_name] = deepcopy(payload)

    async def active_symbols(self) -> list[str]:
        async with self._lock:
            return sorted({position.symbol for position in self._positions.values() if abs(position.position_amt) > 0})

    async def symbol_context(self, symbol: str) -> dict[str, Any]:
        async with self._lock:
            return {
                "positions": [deepcopy(item) for item in self._positions.values() if item.symbol == symbol],
                "market": deepcopy(self._market.get(symbol)),
                "analysis": deepcopy(self._analysis.get(symbol)),
                "position_risks": {
                    key: deepcopy(risk)
                    for key, risk in self._position_risks.items()
                    if risk.symbol == symbol
                },
                "balances": {asset: deepcopy(balance) for asset, balance in self._balances.items()},
                "stream_status": deepcopy(self._stream_status),
                "market_regime": deepcopy(self._market_regime),
            }

    async def all_context(self) -> dict[str, Any]:
        async with self._lock:
            return {
                "positions": [deepcopy(item) for item in self._positions.values()],
                "market": {symbol: deepcopy(item) for symbol, item in self._market.items()},
                "analysis": {symbol: deepcopy(item) for symbol, item in self._analysis.items()},
                "position_risks": {key: deepcopy(item) for key, item in self._position_risks.items()},
                "balances": {asset: deepcopy(balance) for asset, balance in self._balances.items()},
                "stream_status": deepcopy(self._stream_status),
                "market_regime": deepcopy(self._market_regime),
            }

    async def market_view(self, symbol: str) -> MarketSnapshot | None:
        async with self._lock:
            return deepcopy(self._market.get(symbol.upper()))

    async def risk_snapshots(self) -> dict[str, PositionRiskSnapshot]:
        async with self._lock:
            return {key: deepcopy(item) for key, item in self._position_risks.items()}

    async def stream_status_view(self) -> dict[str, dict[str, Any]]:
        async with self._lock:
            return deepcopy(self._stream_status)

    async def positions_view(self) -> list[dict[str, Any]]:
        async with self._lock:
            return self._positions_rows_locked()

    async def position_view(self, symbol: str, position_side: str | None = None) -> list[dict[str, Any]]:
        target_symbol = symbol.upper()
        target_side = position_side.upper() if position_side else None
        rows = await self.positions_view()
        return [
            row for row in rows
            if row["symbol"] == target_symbol and (target_side is None or row["position_side"] == target_side)
        ]

    async def account_view(self) -> dict[str, Any]:
        async with self._lock:
            balances = [item.to_dict() for item in self._balances.values()]
            positions = [item.to_dict() for item in self._positions.values()]
            summary = self._account_summary_locked()
            return {
                "balances": balances,
                "positions": positions,
                "summary": summary,
                "curve": list(self._account_curve),
                "stream_status": deepcopy(self._stream_status),
                "market_regime": deepcopy(self._market_regime),
                "last_analysis_refresh": self._last_analysis_refresh,
            }

    async def metrics_view(self) -> dict[str, Any]:
        async with self._lock:
            return {
                "stream_status": deepcopy(self._stream_status),
                "active_symbol_count": len({position.symbol for position in self._positions.values()}),
                "position_count": len(self._positions),
                "last_analysis_refresh": self._last_analysis_refresh,
                "account_summary": self._account_summary_locked(),
            }

    async def collect_dashboard_sample(self, *, ts: str | None = None) -> None:
        async with self._lock:
            stamp = ts or self._account_summary.get("generated_at") or self._last_analysis_refresh or ensure_ts()
            if not stamp:
                return
            self._collect_dashboard_sample_locked(stamp)

    async def record_dashboard_snapshot(self, *, ts: str | None = None) -> dict[str, Any]:
        async with self._lock:
            stamp = ts or ensure_ts()
            self._collect_dashboard_sample_locked(stamp)
            self._flush_dashboard_locked(stamp)
            return self._dashboard_payload_locked()

    async def flush_dashboard_snapshot(self, *, ts: str | None = None) -> dict[str, Any]:
        async with self._lock:
            stamp = ts or ensure_ts()
            self._flush_dashboard_locked(stamp)
            return self._dashboard_payload_locked()

    async def dashboard_view(self) -> dict[str, Any]:
        async with self._lock:
            return self._dashboard_payload_locked()

    def _dashboard_payload_locked(self) -> dict[str, Any]:
        summary = self._dashboard_summary_locked()
        return {
            "generated_at": summary.get("generated_at"),
            "account": {
                "summary": summary,
                "curve": list(self._account_curve),
                "stream_status": deepcopy(self._stream_status),
                "market_regime": deepcopy(self._market_regime),
                "last_analysis_refresh": self._last_analysis_refresh,
            },
            "positions": self._dashboard_positions_rows_locked(),
        }

    def _positions_rows_locked(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for key, position in self._positions.items():
            row = position.to_dict()
            if key in self._position_risks:
                row["risk"] = self._position_risks[key].to_dict()
            analysis = self._analysis.get(position.symbol)
            if analysis is not None:
                row["analysis"] = analysis.to_dict()
            market = self._market.get(position.symbol)
            if market is not None:
                row["market"] = market.to_dict()
            history = self._position_risk_history.get(key)
            if history:
                row["risk_history"] = list(history)
            rows.append(row)
        rows.sort(key=lambda item: item.get("risk", {}).get("risk_score", 0.0), reverse=True)
        return rows

    def _dashboard_positions_rows_locked(self) -> list[dict[str, Any]]:
        rows = self._positions_rows_locked()
        for row in rows:
            key = position_key(row["symbol"], row["position_side"])
            override = self._dashboard_position_overrides.get(key)
            if override and "risk" in row:
                row["risk"].update(override)
        rows.sort(key=lambda item: item.get("risk", {}).get("risk_score", 0.0), reverse=True)
        return rows

    def _account_summary_locked(self) -> dict[str, Any]:
        summary = deepcopy(self._account_summary)
        summary.update(self._balance_totals_locked())
        if self._last_analysis_refresh:
            summary["last_analysis_refresh"] = self._last_analysis_refresh
        return summary

    def _dashboard_summary_locked(self) -> dict[str, Any]:
        if self._dashboard_summary:
            summary = deepcopy(self._dashboard_summary)
        else:
            summary = self._account_summary_locked()
            if summary and "aggregate_risk_avg_10m" not in summary:
                summary["aggregate_risk_avg_10m"] = round(float(summary.get("aggregate_risk_score", 0.0) or 0.0), 2)
        return summary

    def _balance_totals_locked(self) -> dict[str, float]:
        total_wallet_balance = sum(float(item.balance or 0.0) for item in self._balances.values())
        total_cross_wallet_balance = sum(float(item.cross_wallet_balance or 0.0) for item in self._balances.values())
        total_available_balance = sum(float(item.available_balance or 0.0) for item in self._balances.values())
        total_unrealized_pnl = sum(float(item.cross_unpnl or 0.0) for item in self._balances.values())
        account_equity = total_wallet_balance + total_unrealized_pnl
        return {
            "total_wallet_balance": round(total_wallet_balance, 4),
            "total_cross_wallet_balance": round(total_cross_wallet_balance, 4),
            "total_available_balance": round(total_available_balance, 4),
            "total_unrealized_pnl": round(total_unrealized_pnl, 4),
            "account_equity": round(account_equity, 4),
        }

    @staticmethod
    def _append_history_point(history: deque[dict[str, Any]], point: dict[str, Any]) -> None:
        if history and history[-1].get("ts") == point.get("ts"):
            history[-1] = point
            return
        history.append(point)

    def _collect_dashboard_sample_locked(self, stamp: str) -> None:
        summary = self._account_summary_locked()
        if summary:
            bucket = self._dashboard_account_bucket
            bucket["count"] = int(bucket["count"]) + 1
            bucket["equity_sum"] = float(bucket["equity_sum"]) + float(summary.get("account_equity", 0.0) or 0.0)
            bucket["available_sum"] = float(bucket["available_sum"]) + float(summary.get("total_available_balance", 0.0) or 0.0)
            bucket["unpnl_sum"] = float(bucket["unpnl_sum"]) + float(summary.get("total_unrealized_pnl", 0.0) or 0.0)
            bucket["risk_sum"] = float(bucket["risk_sum"]) + float(summary.get("aggregate_risk_score", 0.0) or 0.0)
            bucket["last_ts"] = stamp

        valid_keys = set(self._positions.keys())
        for key in list(self._dashboard_position_buckets.keys()):
            if key not in valid_keys:
                self._dashboard_position_buckets.pop(key, None)
        for key, risk in self._position_risks.items():
            position = self._positions.get(key)
            if position is None:
                continue
            bucket = self._dashboard_position_buckets.setdefault(key, self._new_position_bucket())
            bucket["count"] = int(bucket["count"]) + 1
            bucket["score_sum"] = float(bucket["score_sum"]) + float(risk.risk_score or 0.0)
            bucket["pnl_sum"] = float(bucket["pnl_sum"]) + float(position_unrealized_pnl_pct(position))
            bucket["last_level"] = str(risk.risk_level or "LOW").upper()
            bucket["last_ts"] = stamp

    def _flush_dashboard_locked(self, stamp: str) -> None:
        self._prune_closed_position_state_locked()
        summary = self._account_summary_locked()
        if summary:
            account_sample = self._average_account_sample_locked(summary)
            self._append_history_point(
                self._account_curve,
                {
                    "ts": stamp,
                    "equity": round(float(account_sample["account_equity"]), 4),
                    "available_balance": round(float(account_sample["total_available_balance"]), 4),
                    "unrealized_pnl": round(float(account_sample["total_unrealized_pnl"]), 4),
                    "risk_score": round(float(account_sample["aggregate_risk_score"]), 2),
                },
            )
            account_sample["aggregate_risk_avg_10m"] = self._history_average_locked(self._account_curve, "risk_score")
            account_sample["account_equity_avg_10m"] = self._history_average_locked(self._account_curve, "equity")
            account_sample["generated_at"] = stamp
            self._dashboard_summary = account_sample
        else:
            self._dashboard_summary = {}

        valid_keys = set(self._positions.keys())
        for key in list(self._position_risk_history.keys()):
            if key not in valid_keys:
                self._position_risk_history.pop(key, None)
        self._dashboard_position_overrides = {}
        sampled_position_scores: list[float] = []
        sampled_position_levels: list[str] = []
        for key, risk in self._position_risks.items():
            position = self._positions.get(key)
            if position is None:
                continue
            risk_sample = self._average_position_sample_locked(key, position, risk)
            history = self._position_risk_history.setdefault(key, deque(maxlen=self._history_limit))
            self._append_history_point(
                history,
                {
                    "ts": stamp,
                    "score": round(float(risk_sample["risk_score"]), 2),
                    "level": str(risk_sample["risk_level"]).upper(),
                    "pnl_pct": round(float(risk_sample["unrealized_pnl_pct_sampled"]), 4),
                },
            )
            risk_sample["risk_score_avg_10m"] = self._history_average_locked(history, "score")
            self._dashboard_position_overrides[key] = risk_sample
            sampled_position_scores.append(float(risk_sample["risk_score"]))
            sampled_position_levels.append(str(risk_sample["risk_level"]))

        if self._dashboard_summary:
            self._dashboard_summary["position_count"] = len(valid_keys)
            self._dashboard_summary["max_position_risk"] = round(max(sampled_position_scores, default=0.0), 2)
            self._dashboard_summary["high_risk_positions"] = sum(
                1 for level in sampled_position_levels if level in {"HIGH", "CRITICAL"}
            )
            self._dashboard_summary["critical_positions"] = sum(
                1 for level in sampled_position_levels if level == "CRITICAL"
            )

        self._dashboard_account_bucket = self._new_account_bucket()
        self._dashboard_position_buckets = {}

    def _prune_closed_position_state_locked(self) -> None:
        valid_keys = set(self._positions.keys())
        active_symbols = {item.symbol for item in self._positions.values()}

        for key in list(self._position_risks.keys()):
            if key not in valid_keys:
                self._position_risks.pop(key, None)
        for key in list(self._position_risk_history.keys()):
            if key not in valid_keys:
                self._position_risk_history.pop(key, None)
        for key in list(self._dashboard_position_overrides.keys()):
            if key not in valid_keys:
                self._dashboard_position_overrides.pop(key, None)
        for key in list(self._dashboard_position_buckets.keys()):
            if key not in valid_keys:
                self._dashboard_position_buckets.pop(key, None)

        for symbol in list(self._market.keys()):
            if symbol not in active_symbols:
                self._market.pop(symbol, None)
        for symbol in list(self._analysis.keys()):
            if symbol not in active_symbols:
                self._analysis.pop(symbol, None)

        if not valid_keys:
            self._dashboard_position_overrides = {}
            self._dashboard_position_buckets = {}
            self._account_summary.update(
                {
                    "aggregate_risk_score": 0.0,
                    "aggregate_risk_level": "LOW",
                    "position_count": 0,
                    "high_risk_positions": 0,
                    "critical_positions": 0,
                    "max_position_risk": 0.0,
                }
            )
            if self._dashboard_summary:
                self._dashboard_summary.update(
                    {
                        "aggregate_risk_score": 0.0,
                        "aggregate_risk_level": "LOW",
                        "aggregate_risk_score_realtime": 0.0,
                        "aggregate_risk_avg_10m": 0.0,
                        "position_count": 0,
                        "high_risk_positions": 0,
                        "critical_positions": 0,
                        "max_position_risk": 0.0,
                    }
                )

    def _average_account_sample_locked(self, summary: dict[str, Any]) -> dict[str, Any]:
        bucket = self._dashboard_account_bucket
        count = int(bucket["count"])
        sampled_risk = self._bucket_average(bucket["risk_sum"], count, summary.get("aggregate_risk_score", 0.0))
        sampled_equity = self._bucket_average(bucket["equity_sum"], count, summary.get("account_equity", 0.0))
        sampled_available = self._bucket_average(bucket["available_sum"], count, summary.get("total_available_balance", 0.0))
        sampled_unpnl = self._bucket_average(bucket["unpnl_sum"], count, summary.get("total_unrealized_pnl", 0.0))
        payload = deepcopy(summary)
        payload["aggregate_risk_score_realtime"] = round(float(summary.get("aggregate_risk_score", 0.0) or 0.0), 2)
        payload["aggregate_risk_score"] = round(sampled_risk, 2)
        payload["aggregate_risk_level"] = self._risk_level_for_score(sampled_risk)
        payload["account_equity_realtime"] = round(float(summary.get("account_equity", 0.0) or 0.0), 4)
        payload["account_equity"] = round(sampled_equity, 4)
        payload["total_available_balance_realtime"] = round(float(summary.get("total_available_balance", 0.0) or 0.0), 4)
        payload["total_available_balance"] = round(float(summary.get("total_available_balance", 0.0) or 0.0), 4)
        payload["total_available_balance_sampled"] = round(sampled_available, 4)
        payload["total_unrealized_pnl_realtime"] = round(float(summary.get("total_unrealized_pnl", 0.0) or 0.0), 4)
        payload["total_unrealized_pnl"] = round(float(summary.get("total_unrealized_pnl", 0.0) or 0.0), 4)
        payload["total_unrealized_pnl_sampled"] = round(sampled_unpnl, 4)
        return payload

    def _average_position_sample_locked(
        self,
        key: str,
        position: PositionSnapshot,
        risk: PositionRiskSnapshot,
    ) -> dict[str, Any]:
        bucket = self._dashboard_position_buckets.get(key)
        count = int(bucket["count"]) if bucket is not None else 0
        sampled_score = self._bucket_average(
            0.0 if bucket is None else bucket["score_sum"],
            count,
            risk.risk_score,
        )
        sampled_pnl_pct = self._bucket_average(
            0.0 if bucket is None else bucket["pnl_sum"],
            count,
            position_unrealized_pnl_pct(position),
        )
        return {
            "risk_score_realtime": round(float(risk.risk_score or 0.0), 2),
            "risk_score": round(sampled_score, 2),
            "risk_level": self._risk_level_for_score(sampled_score),
            "unrealized_pnl_pct_sampled": round(sampled_pnl_pct, 4),
            "generated_at": bucket.get("last_ts") if bucket is not None else risk.generated_at,
        }

    def _history_average_locked(self, history: deque[dict[str, Any]], field: str) -> float:
        if not history:
            return 0.0
        cutoff = utc_now() - self._dashboard_average_window
        values: list[float] = []
        for point in history:
            stamp = point.get("ts")
            if not stamp:
                continue
            try:
                if parse_ts(stamp) < cutoff:
                    continue
            except ValueError:
                continue
            values.append(float(point.get(field, 0.0) or 0.0))
        if not values:
            values = [float(history[-1].get(field, 0.0) or 0.0)]
        return round(sum(values) / len(values), 2)

    @staticmethod
    def _bucket_average(total: float | int | str | None, count: int, fallback: float | int | None) -> float:
        if count > 0:
            return float(total or 0.0) / count
        return float(fallback or 0.0)

    @staticmethod
    def _new_account_bucket() -> dict[str, float | int | str | None]:
        return {
            "count": 0,
            "equity_sum": 0.0,
            "available_sum": 0.0,
            "unpnl_sum": 0.0,
            "risk_sum": 0.0,
            "last_ts": None,
        }

    @staticmethod
    def _new_position_bucket() -> dict[str, float | int | str | None]:
        return {
            "count": 0,
            "score_sum": 0.0,
            "pnl_sum": 0.0,
            "last_level": None,
            "last_ts": None,
        }

    @staticmethod
    def _risk_level_for_score(score: float) -> str:
        if score >= 75.0:
            return "CRITICAL"
        if score >= 50.0:
            return "HIGH"
        if score >= 25.0:
            return "ELEVATED"
        return "LOW"
