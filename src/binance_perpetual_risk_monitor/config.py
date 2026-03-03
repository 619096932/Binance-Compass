from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
import ssl


def _default_data_root() -> Path:
    return Path.cwd() / "data" / "risk_monitor"


@dataclass(slots=True)
class StorageSettings:
    data_root: Path = field(default_factory=_default_data_root)
    retention_days: int = 3
    checkpoint_interval_secs: int = 15
    cleanup_interval_mins: int = 30

    @property
    def alerts_path(self) -> Path:
        return self.data_root / "alerts" / "alerts.jsonl"

    @property
    def events_path(self) -> Path:
        return self.data_root / "logs" / "risk_events.jsonl"

    @property
    def latest_positions_path(self) -> Path:
        return self.data_root / "state" / "latest_positions.json"

    @property
    def latest_account_path(self) -> Path:
        return self.data_root / "state" / "latest_account.json"

    @property
    def latest_metrics_path(self) -> Path:
        return self.data_root / "state" / "latest_metrics.json"


@dataclass(slots=True)
class BinanceSettings:
    rest_base_url: str = "https://fapi.binance.com"
    futures_ws_base_url: str = "wss://fstream.binance.com"
    spot_rest_base_url: str = "https://api.binance.com"
    spot_ws_base_url: str = "wss://stream.binance.com:9443"
    api_key: str = ""
    api_secret: str = ""

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_key and self.api_secret)


@dataclass(slots=True)
class NetworkSettings:
    ssl_verify: bool = True
    ca_bundle_path: Path | None = None
    request_timeout_seconds: int = 15
    retry_attempts: int = 2
    retry_backoff_seconds: float = 1.0
    recv_window_ms: int = 5000

    def http_verify(self) -> bool | str:
        if not self.ssl_verify:
            return False
        if self.ca_bundle_path:
            return str(self.ca_bundle_path)
        return True

    def websocket_ssl_context(self) -> ssl.SSLContext:
        if not self.ssl_verify:
            return ssl._create_unverified_context()
        if self.ca_bundle_path:
            return ssl.create_default_context(cafile=str(self.ca_bundle_path))
        return ssl.create_default_context()


@dataclass(slots=True)
class StreamSettings:
    listen_key_keepalive_secs: int = 45 * 60
    reconnect_backoff_secs: int = 3
    market_symbol_refresh_secs: int = 5
    market_stale_after_secs: int = 12
    symbol_recompute_min_interval_ms: int = 2000
    dashboard_emit_interval_secs: int = 30
    dashboard_average_window_secs: int = 10 * 60
    dashboard_history_points: int = 180
    futures_depth_levels: int = 5
    futures_depth_speed: str = "100ms"


@dataclass(slots=True)
class AnalysisSettings:
    base_url: str = "http://127.0.0.1:8000/api/v1"
    refresh_interval_secs: int = 180
    request_timeout_seconds: int = 15
    default_predict_interval: str = "15m"


@dataclass(slots=True)
class RiskSettings:
    alert_cooldown_secs: int = 180
    high_risk_threshold: float = 50.0
    critical_risk_threshold: float = 75.0
    margin_call_active_secs: int = 300
    liquidation_buffer_critical_pct: float = 1.5
    liquidation_buffer_high_pct: float = 3.0
    stop_buffer_critical_pct: float = 0.6
    stop_buffer_high_pct: float = 1.5
    spread_warn_bps: float = 20.0
    spread_critical_bps: float = 50.0
    basis_warn_bps: float = 18.0
    basis_critical_bps: float = 45.0
    flash_dump_alert_threshold: float = 70.0
    pnl_loss_warn_pct: float = 1.2
    pnl_loss_critical_pct: float = 3.5
    trend_htf_adverse_scale: float = 1600.0
    trend_ltf_adverse_scale: float = 1200.0
    trend_htf_support_floor: float = 0.012
    trend_ltf_support_floor: float = 0.005
    score_growth_warn: float = 2.0
    score_growth_critical: float = 8.0
    rating_score_warn: float = 58.0
    rating_score_critical: float = 42.0
    score_mean_gap_warn: float = 8.0
    score_mean_gap_critical: float = 18.0
    signal_strength_warn: float = 52.0
    signal_strength_critical: float = 34.0
    missing_market_penalty: float = 28.0
    stale_market_penalty: float = 18.0
    missing_analysis_penalty: float = 24.0
    stale_analysis_penalty: float = 16.0
    missing_prediction_penalty: float = 14.0
    prediction_error_penalty: float = 24.0
    factor_rise_alpha: float = 0.42
    factor_decay_alpha: float = 0.16
    factor_deadband: float = 3.0
    score_rise_alpha: float = 0.32
    score_decay_alpha: float = 0.14
    score_deadband: float = 2.5
    score_step_up_max: float = 8.0
    score_step_down_max: float = 5.0
    level_hysteresis_margin: float = 6.0


@dataclass(slots=True)
class RiskMonitorConfig:
    storage: StorageSettings = field(default_factory=StorageSettings)
    binance: BinanceSettings = field(default_factory=BinanceSettings)
    network: NetworkSettings = field(default_factory=NetworkSettings)
    streams: StreamSettings = field(default_factory=StreamSettings)
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    risk: RiskSettings = field(default_factory=RiskSettings)

    def ensure_directories(self) -> None:
        for path in (
            self.storage.alerts_path.parent,
            self.storage.events_path.parent,
            self.storage.latest_positions_path.parent,
        ):
            path.mkdir(parents=True, exist_ok=True)


def load_risk_monitor_config() -> RiskMonitorConfig:
    _load_env_files()
    config = RiskMonitorConfig()
    _load_network_env(config.network)
    _load_binance_env(config.binance)
    _load_analysis_env(config.analysis)
    config.ensure_directories()
    return config


def _load_env_files() -> None:
    candidates: list[Path] = []
    explicit = os.getenv("RISK_MONITOR_ENV_FILE")
    if explicit:
        candidates.append(Path(explicit).expanduser())
    cwd = Path.cwd()
    candidates.extend([cwd / ".env.risk-monitor", cwd / ".env"])
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or not path.exists():
            continue
        seen.add(path)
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

    timeout_raw = os.getenv("RISK_MONITOR_TIMEOUT_SECONDS")
    if timeout_raw:
        network.request_timeout_seconds = max(int(timeout_raw), 5)


def _load_binance_env(binance: BinanceSettings) -> None:
    binance.api_key = (
        os.getenv("BINANCE_FUTURES_API_KEY")
        or os.getenv("BINANCE_API_KEY")
        or ""
    )
    binance.api_secret = (
        os.getenv("BINANCE_FUTURES_API_SECRET")
        or os.getenv("BINANCE_API_SECRET")
        or ""
    )


def _load_analysis_env(analysis: AnalysisSettings) -> None:
    analysis.base_url = os.getenv("RISK_ANALYSIS_BASE_URL", analysis.base_url).rstrip("/")
    refresh_raw = os.getenv("RISK_ANALYSIS_REFRESH_SECS")
    if refresh_raw:
        analysis.refresh_interval_secs = max(int(refresh_raw), 30)


def _parse_bool(value: str, default: bool) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default
