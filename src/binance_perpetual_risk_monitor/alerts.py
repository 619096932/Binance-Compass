from __future__ import annotations

from uuid import uuid4

from .config import RiskMonitorConfig
from .domain import PositionRiskSnapshot
from .event_streams import JsonlEventStream
from .timeutils import ensure_ts, parse_ts, utc_now


class AlertDispatcher:
    def __init__(self, config: RiskMonitorConfig, alert_stream: JsonlEventStream) -> None:
        self.config = config
        self.alert_stream = alert_stream
        self._last_sent_at: dict[str, str] = {}
        self._last_risk_level: dict[str, str] = {}
        self._last_risk_score: dict[str, float] = {}

    async def emit_system_alert(
        self,
        *,
        level: str,
        title: str,
        message: str,
        reason: str,
        cooldown_key: str,
        meta: dict | None = None,
    ) -> None:
        if not self._should_emit(cooldown_key):
            return
        await self.alert_stream.emit(
            {
                "alert_id": uuid4().hex,
                "category": "system",
                "level": level,
                "reason": reason,
                "title": title,
                "message": message,
                "meta": meta or {},
                "ts": ensure_ts(),
            }
        )
        self._last_sent_at[cooldown_key] = ensure_ts()

    async def evaluate_position_risk(self, risk: PositionRiskSnapshot) -> None:
        if risk.risk_level not in {"HIGH", "CRITICAL"} and "flash_impulse" not in risk.reasons:
            return
        cooldown_key = f"{risk.key}:{','.join(risk.reasons[:3])}:{risk.risk_level}"
        previous_level = self._last_risk_level.get(risk.key)
        previous_score = self._last_risk_score.get(risk.key, 0.0)
        should_emit = (
            previous_level != risk.risk_level
            or abs(risk.risk_score - previous_score) >= 10.0
            or self._should_emit(cooldown_key)
        )
        if not should_emit:
            return
        title = f"{risk.symbol} {risk.position_side} 风险 {risk.risk_level}"
        message = (
            f"风险分 {risk.risk_score:.1f}，原因: {', '.join(risk.reasons[:4]) or 'risk_spike'}，"
            f"未实现盈亏 {risk.unrealized_pnl_pct:.2f}%"
        )
        await self.alert_stream.emit(
            {
                "alert_id": uuid4().hex,
                "category": "position",
                "level": "CRITICAL" if risk.risk_level == "CRITICAL" else "WARN",
                "reason": risk.reasons[0] if risk.reasons else "risk_spike",
                "title": title,
                "message": message,
                "symbol": risk.symbol,
                "position_side": risk.position_side,
                "risk_score": round(risk.risk_score, 2),
                "risk_level": risk.risk_level,
                "reasons": risk.reasons,
                "metrics": risk.metrics,
                "ts": ensure_ts(),
            }
        )
        self._last_sent_at[cooldown_key] = ensure_ts()
        self._last_risk_level[risk.key] = risk.risk_level
        self._last_risk_score[risk.key] = risk.risk_score

    def _should_emit(self, key: str) -> bool:
        last = self._last_sent_at.get(key)
        if last is None:
            return True
        elapsed = (utc_now() - parse_ts(last)).total_seconds()
        return elapsed >= self.config.risk.alert_cooldown_secs
