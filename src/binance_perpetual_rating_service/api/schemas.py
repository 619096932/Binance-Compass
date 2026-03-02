from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator


class PredictBatchRequest(BaseModel):
    symbols: list[str] = Field(default_factory=list)
    intervals: list[str] = Field(default_factory=list)


class RatingConfigPatch(BaseModel):
    auto_analyze_interval_mins: int | None = None
    score_mean_periods: int | None = None
    htf_interval: str | None = None
    ltf_interval: str | None = None


class PredictConfigPatch(BaseModel):
    look_ahead_bars: int | None = None
    surge_threshold_pct: float | None = None
    crash_threshold_pct: float | None = None
    bg_analyze_interval: str | None = None
    max_age_bars: int | None = None

    @field_validator("surge_threshold_pct")
    @classmethod
    def normalize_surge_threshold(cls, value: float | None) -> float | None:
        if value is None:
            return None
        normalized = abs(float(value))
        if normalized == 0.0:
            raise ValueError("surge_threshold_pct 不能为 0")
        return normalized

    @field_validator("crash_threshold_pct")
    @classmethod
    def normalize_crash_threshold(cls, value: float | None) -> float | None:
        if value is None:
            return None
        normalized = -abs(float(value))
        if normalized == 0.0:
            raise ValueError("crash_threshold_pct 不能为 0")
        return normalized


class ConfigPatchRequest(BaseModel):
    rating: RatingConfigPatch | None = None
    predict: PredictConfigPatch | None = None


def success_response(data: Any = None, msg: str = "success", code: int = 200) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "msg": msg}
    if data is not None:
        payload["data"] = data
    return payload
