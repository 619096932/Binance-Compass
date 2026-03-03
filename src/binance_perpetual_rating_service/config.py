from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .timeframes import interval_to_minutes


def _default_data_root() -> Path:
    return Path.cwd() / "data"


PREDICT_DEFAULTS = {
    "look_ahead_bars": 6,
    "surge_threshold_pct": 2.0,
    "crash_threshold_pct": -2.0,
    "volatility_window": 20,
    "liquidity_bucket_high_quote_volume_24h": 250_000_000.0,
    "liquidity_bucket_mid_quote_volume_24h": 40_000_000.0,
    "high_liquidity_threshold_multiplier": 1.8,
    "mid_liquidity_threshold_multiplier": 1.6,
    "low_liquidity_threshold_multiplier": 1.4,
    "max_age_bars": 40,
}


@dataclass(slots=True)
class RateLimitSettings:
    max_weight_per_minute: int = 900
    max_parallel_requests: int = 6
    exchange_info_weight: int = 5
    ticker_weight: int = 5
    kline_weight: int = 2
    funding_weight: int = 1
    open_interest_weight: int = 1


@dataclass(slots=True)
class StorageSettings:
    data_root: Path = field(default_factory=_default_data_root)
    retention_days: int = 3
    sweep_interval_mins: int = 30

    @property
    def config_path(self) -> Path:
        return self.data_root / "config" / "system_config.json"

    @property
    def rating_snapshot_path(self) -> Path:
        return self.data_root / "rating" / "snapshots.jsonl"

    @property
    def rating_history_dir(self) -> Path:
        return self.data_root / "rating" / "history"

    @property
    def prediction_history_dir(self) -> Path:
        return self.data_root / "predict" / "history"

    @property
    def market_cache_dir(self) -> Path:
        return self.data_root / "market_cache"

    @property
    def prediction_model_dir(self) -> Path:
        return self.data_root / "models"

    @property
    def execution_log_path(self) -> Path:
        return self.data_root / "logs" / "execution_events.jsonl"


@dataclass(slots=True)
class NetworkSettings:
    ssl_verify: bool = True
    ca_bundle_path: Path | None = None
    request_timeout_seconds: int = 30
    retry_attempts: int = 2
    retry_backoff_seconds: float = 0.8


@dataclass(slots=True)
class RatingSettings:
    auto_analyze_interval_mins: int = 5
    score_mean_periods: int = 12
    htf_interval: str = "1h"
    ltf_interval: str = "15m"
    kline_limit: int = 192
    universe_size: int = 120
    min_quote_volume: float = 5_000_000.0
    top_n: int = 50
    analysis_workers: int = 8
    weight_volatility: float = 0.45
    weight_trend: float = 0.55
    weight_liquidity: float = 0.10
    trade_candidate_score_floor: float = 50.0
    trade_min_continuous_trend_motion: float = 30.0
    trade_trend_motion_lookback_points: int = 8
    trade_long_entry_min_trend: float = 0.003
    trade_long_entry_min_momentum: float = 0.002
    trade_long_pullback_guard_points: float = 5.0
    trade_spike_atr_multiplier: float = 1.5
    warm_prediction_enabled: bool = True

    @property
    def normalized_weights(self) -> tuple[float, float, float]:
        total = self.weight_volatility + self.weight_trend + self.weight_liquidity
        if total <= 0:
            return 0.4090909, 0.5, 0.0909091
        return (
            self.weight_volatility / total,
            self.weight_trend / total,
            self.weight_liquidity / total,
        )


@dataclass(slots=True)
class ConditionalScenario:
    past_bars: int
    past_move_pct: float
    future_bars: int
    future_move_pct: float


@dataclass(slots=True)
class PredictSettings:
    look_ahead_bars: int = 6
    surge_threshold_pct: float = 2.0
    crash_threshold_pct: float = -2.0
    bg_analyze_interval: str = "15m"
    train_window_bars: int = 1500
    max_age_bars: int = 40
    prediction_workers: int = 6
    feature_version: str = "v1"
    label_version: str = "v1"
    batch_cache_ttl_seconds: int = 120
    label_mode: str = "dynamic_window_event_v1"
    dynamic_threshold_enabled: bool = True
    volatility_window: int = 20
    liquidity_bucket_mode: str = "est_daily_quote_volume"
    liquidity_bucket_high_quote_volume_24h: float = 250_000_000.0
    liquidity_bucket_mid_quote_volume_24h: float = 40_000_000.0
    high_liquidity_threshold_multiplier: float = 1.8
    mid_liquidity_threshold_multiplier: float = 1.6
    low_liquidity_threshold_multiplier: float = 1.4
    conditional_scenarios: list[ConditionalScenario] = field(
        default_factory=lambda: [
            ConditionalScenario(past_bars=4, past_move_pct=2.0, future_bars=4, future_move_pct=1.0),
            ConditionalScenario(past_bars=8, past_move_pct=3.0, future_bars=8, future_move_pct=2.0),
        ]
    )

    @property
    def interval_minutes(self) -> int:
        return interval_to_minutes(self.bg_analyze_interval)

    @property
    def model_valid_minutes(self) -> int:
        return self.interval_minutes * self.max_age_bars

    def config_hash(self, symbol: str, interval: str) -> str:
        payload = {
            "symbol": symbol,
            "interval": interval,
            "look_ahead_bars": self.look_ahead_bars,
            "surge_threshold_pct": self.surge_threshold_pct,
            "crash_threshold_pct": self.crash_threshold_pct,
            "train_window_bars": self.train_window_bars,
            "max_age_bars": self.max_age_bars,
            "feature_version": self.feature_version,
            "label_version": self.label_version,
            "label_mode": self.label_mode,
            "dynamic_threshold_enabled": self.dynamic_threshold_enabled,
            "volatility_window": self.volatility_window,
            "liquidity_bucket_mode": self.liquidity_bucket_mode,
            "liquidity_bucket_high_quote_volume_24h": self.liquidity_bucket_high_quote_volume_24h,
            "liquidity_bucket_mid_quote_volume_24h": self.liquidity_bucket_mid_quote_volume_24h,
            "high_liquidity_threshold_multiplier": self.high_liquidity_threshold_multiplier,
            "mid_liquidity_threshold_multiplier": self.mid_liquidity_threshold_multiplier,
            "low_liquidity_threshold_multiplier": self.low_liquidity_threshold_multiplier,
            "conditional_scenarios": [asdict(item) for item in self.conditional_scenarios],
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=True)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


@dataclass(slots=True)
class AppConfig:
    storage: StorageSettings = field(default_factory=StorageSettings)
    network: NetworkSettings = field(default_factory=NetworkSettings)
    rate_limit: RateLimitSettings = field(default_factory=RateLimitSettings)
    rating: RatingSettings = field(default_factory=RatingSettings)
    predict: PredictSettings = field(default_factory=PredictSettings)

    def ensure_directories(self) -> None:
        for path in (
            self.storage.data_root,
            self.storage.config_path.parent,
            self.storage.rating_history_dir,
            self.storage.prediction_history_dir,
            self.storage.market_cache_dir,
            self.storage.prediction_model_dir,
            self.storage.rating_snapshot_path.parent,
            self.storage.execution_log_path.parent,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def editable_dict(self) -> dict[str, Any]:
        return {
            "rating": asdict(self.rating),
            "predict": {
                "look_ahead_bars": self.predict.look_ahead_bars,
                "surge_threshold_pct": self.predict.surge_threshold_pct,
                "crash_threshold_pct": self.predict.crash_threshold_pct,
                "bg_analyze_interval": self.predict.bg_analyze_interval,
                "max_age_bars": self.predict.max_age_bars,
                "dynamic_threshold_enabled": self.predict.dynamic_threshold_enabled,
                "volatility_window": self.predict.volatility_window,
                "liquidity_bucket_high_quote_volume_24h": self.predict.liquidity_bucket_high_quote_volume_24h,
                "liquidity_bucket_mid_quote_volume_24h": self.predict.liquidity_bucket_mid_quote_volume_24h,
                "high_liquidity_threshold_multiplier": self.predict.high_liquidity_threshold_multiplier,
                "mid_liquidity_threshold_multiplier": self.predict.mid_liquidity_threshold_multiplier,
                "low_liquidity_threshold_multiplier": self.predict.low_liquidity_threshold_multiplier,
            },
        }


def sanitize_predict_settings(settings: PredictSettings) -> bool:
    changed = False
    normalized_look_ahead = max(int(settings.look_ahead_bars), 1)
    if settings.look_ahead_bars != normalized_look_ahead:
        settings.look_ahead_bars = normalized_look_ahead
        changed = True

    normalized_surge = abs(float(settings.surge_threshold_pct))
    if normalized_surge == 0.0:
        normalized_surge = float(PREDICT_DEFAULTS["surge_threshold_pct"])
    if settings.surge_threshold_pct != normalized_surge:
        settings.surge_threshold_pct = normalized_surge
        changed = True

    normalized_crash = -abs(float(settings.crash_threshold_pct))
    if normalized_crash == 0.0:
        normalized_crash = float(PREDICT_DEFAULTS["crash_threshold_pct"])
    if settings.crash_threshold_pct != normalized_crash:
        settings.crash_threshold_pct = normalized_crash
        changed = True

    normalized_window = max(int(settings.volatility_window), 5)
    if settings.volatility_window != normalized_window:
        settings.volatility_window = normalized_window
        changed = True

    normalized_max_age = max(int(settings.max_age_bars), 1)
    if settings.max_age_bars != normalized_max_age:
        settings.max_age_bars = normalized_max_age
        changed = True

    if float(settings.liquidity_bucket_high_quote_volume_24h) <= 0.0:
        settings.liquidity_bucket_high_quote_volume_24h = float(
            PREDICT_DEFAULTS["liquidity_bucket_high_quote_volume_24h"]
        )
        changed = True

    if float(settings.liquidity_bucket_mid_quote_volume_24h) <= 0.0:
        settings.liquidity_bucket_mid_quote_volume_24h = float(
            PREDICT_DEFAULTS["liquidity_bucket_mid_quote_volume_24h"]
        )
        changed = True

    if settings.liquidity_bucket_high_quote_volume_24h < settings.liquidity_bucket_mid_quote_volume_24h:
        (
            settings.liquidity_bucket_high_quote_volume_24h,
            settings.liquidity_bucket_mid_quote_volume_24h,
        ) = (
            settings.liquidity_bucket_mid_quote_volume_24h,
            settings.liquidity_bucket_high_quote_volume_24h,
        )
        changed = True

    multiplier_defaults = (
        ("high_liquidity_threshold_multiplier", float(PREDICT_DEFAULTS["high_liquidity_threshold_multiplier"])),
        ("mid_liquidity_threshold_multiplier", float(PREDICT_DEFAULTS["mid_liquidity_threshold_multiplier"])),
        ("low_liquidity_threshold_multiplier", float(PREDICT_DEFAULTS["low_liquidity_threshold_multiplier"])),
    )
    for field_name, fallback in multiplier_defaults:
        current = float(getattr(settings, field_name))
        if current <= 0.0:
            setattr(settings, field_name, fallback)
            changed = True
    return changed


def _merge_dataclass(instance: Any, data: dict[str, Any]) -> Any:
    for key, value in data.items():
        if not hasattr(instance, key):
            continue
        current = getattr(instance, key)
        if isinstance(current, ConditionalScenario):
            setattr(instance, key, ConditionalScenario(**value))
            continue
        if isinstance(current, list) and key == "conditional_scenarios":
            setattr(instance, key, [ConditionalScenario(**item) for item in value])
            continue
        setattr(instance, key, value)
    return instance


def load_app_config() -> AppConfig:
    _load_env_files()
    config = AppConfig()
    _load_network_env(config.network)
    config.ensure_directories()
    path = config.storage.config_path
    if not path.exists():
        return config

    raw = json.loads(path.read_text(encoding="utf-8"))
    if "rating" in raw:
        _merge_dataclass(config.rating, raw["rating"])
    if "predict" in raw:
        predict_payload = dict(raw["predict"])
        if "conditional_scenarios" in predict_payload:
            predict_payload["conditional_scenarios"] = [
                ConditionalScenario(**item) for item in predict_payload["conditional_scenarios"]
            ]
        _merge_dataclass(config.predict, predict_payload)
    if sanitize_predict_settings(config.predict):
        save_editable_config(config)
    return config


def save_editable_config(config: AppConfig) -> None:
    payload = config.editable_dict()
    path = config.storage.config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_network_env(network: NetworkSettings) -> None:
    verify_raw = os.getenv("BINANCE_SSL_VERIFY")
    if verify_raw is not None:
        network.ssl_verify = _parse_bool(verify_raw, default=True)

    ca_path = (
        os.getenv("BINANCE_CA_BUNDLE")
        or os.getenv("SSL_CERT_FILE")
        or os.getenv("REQUESTS_CA_BUNDLE")
    )
    if ca_path:
        network.ca_bundle_path = Path(ca_path).expanduser()


def _load_env_files() -> None:
    candidates = [Path.cwd() / ".env.main", Path.cwd() / ".env"]
    for path in candidates:
        if path.exists():
            _load_env_file(path)


def _load_env_file(path: Path) -> None:
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if value and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _parse_bool(value: str, default: bool) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default
