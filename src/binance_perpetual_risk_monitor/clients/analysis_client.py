from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from ssl import SSLContext
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..config import AnalysisSettings
from ..domain import AnalysisSnapshot
from ..timeutils import ensure_ts


@dataclass(slots=True)
class AnalysisClient:
    settings: AnalysisSettings

    async def close(self) -> None:
        return None

    async def fetch_context(
        self,
        symbols: list[str],
    ) -> tuple[dict[str, Any] | None, dict[str, AnalysisSnapshot], str]:
        normalized = _normalize_symbols(symbols)
        if not normalized:
            return None, {}, ensure_ts()

        regime, leaderboard_payload, predictions, request_errors = await self._fetch_all(normalized)
        fetched_at = ensure_ts()
        leaderboard_data = leaderboard_payload.get("data", {}) if isinstance(leaderboard_payload, dict) else {}
        leaderboard = leaderboard_data.get("items", [])
        leaderboard_stale = bool(leaderboard_data.get("stale", False))
        leaderboard_generated_at = _nullable_str(leaderboard_data.get("generated_at"))

        leaderboard_map = {
            (item.get("symbol") or "").upper(): item for item in leaderboard
            if (item.get("symbol") or "").upper()
        }
        prediction_map = {
            (item.get("symbol") or "").upper(): item for item in predictions
            if (item.get("symbol") or "").upper()
        }

        snapshots: dict[str, AnalysisSnapshot] = {}
        regime_data = regime or {}
        for symbol in normalized:
            item = leaderboard_map.get(symbol, {})
            prediction_payload = prediction_map.get(symbol)
            prediction_status = "missing"
            prediction_error = None
            quality_issues: list[str] = []

            if "leaderboard" in request_errors:
                rating_status = "error"
                quality_issues.append("rating_service_error")
            elif item:
                rating_status = "stale" if leaderboard_stale else "ok"
                if leaderboard_stale:
                    quality_issues.append("rating_stale")
            else:
                rating_status = "missing"
                quality_issues.append("rating_missing")

            if "predict" in request_errors:
                prediction_status = "error"
                prediction_error = request_errors["predict"]
                quality_issues.append("prediction_service_error")
            elif prediction_payload is None:
                prediction_status = "missing"
                quality_issues.append("prediction_missing")
            else:
                prediction_status = str(prediction_payload.get("status", "ok") or "ok").lower()
                if prediction_status != "ok":
                    prediction_error = _nullable_str(prediction_payload.get("error")) or f"prediction_{prediction_status}"
                    quality_issues.append("prediction_error")

            prediction = prediction_payload if prediction_status == "ok" and prediction_payload else {}
            context_status = _resolve_context_status(rating_status, prediction_status)
            snapshots[symbol] = AnalysisSnapshot(
                symbol=symbol,
                rating_score=float(item.get("score", 0.0) or 0.0),
                score_growth=float(item.get("score_growth", 0.0) or 0.0),
                score_mean=float(item.get("score_mean", 0.0) or 0.0),
                signal=str(item.get("signal", "neutral") or "neutral"),
                signal_strength=float(item.get("signal_strength", 0.0) or 0.0),
                trend_htf=float(item.get("trend_htf", 0.0) or 0.0),
                trend_ltf=float(item.get("trend_ltf", 0.0) or 0.0),
                predict_surge=float(prediction.get("surge_prob", item.get("predict_surge", 0.0)) or 0.0),
                predict_crash=float(prediction.get("crash_prob", item.get("predict_crash", 0.0)) or 0.0),
                trade_bias=_nullable_str(prediction.get("trade_bias")),
                trade_setup_valid=prediction.get("trade_setup_valid"),
                entry_trigger_price=_nullable_float(prediction.get("entry_trigger_price")),
                take_profit_price_base=_nullable_float(prediction.get("take_profit_price_base")),
                take_profit_price_stretch=_nullable_float(prediction.get("take_profit_price_stretch")),
                stop_loss_price_base=_nullable_float(prediction.get("stop_loss_price_base")),
                stop_loss_price_hard=_nullable_float(prediction.get("stop_loss_price_hard")),
                risk_reward_base=_nullable_float(prediction.get("risk_reward_base")),
                risk_reward_stretch=_nullable_float(prediction.get("risk_reward_stretch")),
                trade_summary=_build_trade_summary(
                    item=item,
                    prediction=prediction,
                    rating_status=rating_status,
                    prediction_status=prediction_status,
                    prediction_error=prediction_error,
                ),
                market_regime_status=_nullable_str(regime_data.get("status")),
                market_regime_recommendation=_nullable_str(regime_data.get("trade_recommendation")),
                market_regime_confidence=_nullable_float(regime_data.get("confidence")),
                context_status=context_status,
                rating_status=rating_status,
                prediction_status=prediction_status,
                rating_generated_at=leaderboard_generated_at,
                prediction_generated_at=_nullable_str((prediction_payload or {}).get("generated_at")),
                prediction_error=prediction_error,
                quality_issues=quality_issues,
                fetched_at=fetched_at,
            )
        return regime, snapshots, fetched_at

    async def _fetch_all(
        self,
        symbols: list[str],
    ) -> tuple[dict[str, Any] | None, dict[str, Any], list[dict[str, Any]], dict[str, str]]:
        regime_task = self._get("/rating/regime")
        leaderboard_task = self._get(
            "/rating/leaderboard",
            params={
                "page": 1,
                "size": max(len(symbols), 1),
                "sort_col": "score",
                "sort_desc": "true",
                "filter": "all",
                "symbols": ",".join(symbols),
            },
        )
        predict_task = self._post(
            "/predict/batch",
            json_payload={
                "symbols": symbols,
                "intervals": [self.settings.default_predict_interval],
            },
        )
        regime_payload, leaderboard_payload, predict_payload = await asyncio.gather(
            regime_task,
            leaderboard_task,
            predict_task,
            return_exceptions=True,
        )
        request_errors: dict[str, str] = {}

        if isinstance(regime_payload, Exception):
            regime = None
            request_errors["regime"] = str(regime_payload)
        else:
            regime = regime_payload.get("data")

        if isinstance(leaderboard_payload, Exception):
            leaderboard_data: dict[str, Any] = {}
            request_errors["leaderboard"] = str(leaderboard_payload)
        else:
            leaderboard_data = leaderboard_payload

        if isinstance(predict_payload, Exception):
            predictions: list[dict[str, Any]] = []
            request_errors["predict"] = str(predict_payload)
        else:
            predictions = predict_payload.get("data", [])

        return regime, leaderboard_data, predictions, request_errors

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._request_json("GET", path, params=params)

    async def _post(self, path: str, *, json_payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request_json("POST", path, json_payload=json_payload)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            _sync_request_json,
            self.settings.base_url,
            method,
            path,
            self.settings.request_timeout_seconds,
            params,
            json_payload,
            None,
        )


def _normalize_symbols(symbols: list[str]) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        symbol = raw.strip().upper()
        if not symbol:
            continue
        if symbol not in seen:
            unique.append(symbol)
            seen.add(symbol)
    return unique


def _nullable_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _nullable_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _resolve_context_status(rating_status: str, prediction_status: str) -> str:
    if rating_status == "ok" and prediction_status == "ok":
        return "ok"
    if rating_status in {"missing", "error"} and prediction_status in {"missing", "error"}:
        return "missing"
    return "degraded"


def _build_trade_summary(
    *,
    item: dict[str, Any],
    prediction: dict[str, Any],
    rating_status: str,
    prediction_status: str,
    prediction_error: str | None,
) -> str | None:
    summary = _nullable_str(prediction.get("trade_summary"))
    if summary:
        return summary

    if prediction_status == "error":
        detail = prediction_error or "上游预测服务失败"
        return f"预测不可用: {detail}"
    if prediction_status == "missing":
        if rating_status == "ok":
            signal = _nullable_str(item.get("signal")) or "neutral"
            return f"仅有评级上下文: 当前信号 {signal}，预测结果暂缺。"
        if rating_status == "stale":
            return "评级上下文已过期，预测结果暂缺。"
        return "分析上下文缺失: 评级与预测结果均不可用。"
    if rating_status == "stale":
        signal = _nullable_str(item.get("signal")) or "neutral"
        return f"评级上下文已过期: 当前快照信号 {signal}。"
    if rating_status == "missing":
        return "仅有预测上下文: 当前符号不在实时评级覆盖范围内。"
    return None


def _sync_request_json(
    base_url: str,
    method: str,
    path: str,
    timeout: int,
    params: dict[str, Any] | None,
    json_payload: dict[str, Any] | None,
    ssl_context: SSLContext | None,
) -> dict[str, Any]:
    url = _build_url(base_url, path, params)
    data = None
    headers = {"Accept": "application/json"}
    if json_payload is not None:
        data = json.dumps(json_payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(url, method=method, data=data, headers=headers)
    try:
        with urlopen(request, timeout=timeout, context=ssl_context) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Network error: {exc}") from exc


def _build_url(base_url: str, path: str, params: dict[str, Any] | None) -> str:
    root = base_url.rstrip("/")
    final_path = path if path.startswith("/") else f"/{path}"
    url = f"{root}{final_path}"
    if not params:
        return url
    query = urlencode([(key, value) for key, value in params.items() if value is not None], doseq=True)
    return f"{url}?{query}"
