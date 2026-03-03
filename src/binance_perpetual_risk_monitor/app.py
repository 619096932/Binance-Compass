from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from .alerts import AlertDispatcher
from .api import preview_router, router
from .clients import AnalysisClient, BinancePrivateClient
from .config import RiskMonitorConfig, load_risk_monitor_config
from .event_streams import JsonlEventStream, LiveEventStream
from .monitor import RiskMonitorService
from .risk_engine import RiskEngine
from .state import RiskState
from .storage import RiskJsonStore
from .timeutils import ensure_ts


@dataclass(slots=True)
class RiskMonitorContainer:
    config: RiskMonitorConfig
    store: RiskJsonStore
    state: RiskState
    event_stream: JsonlEventStream
    alert_stream: JsonlEventStream
    dashboard_stream: LiveEventStream
    risk_engine: RiskEngine
    alert_dispatcher: AlertDispatcher
    binance_client: BinancePrivateClient
    analysis_client: AnalysisClient
    monitor: RiskMonitorService

    async def close(self) -> None:
        if self.monitor.running:
            await self.monitor.stop()
            return
        await self.binance_client.close()
        await self.analysis_client.close()


def build_container(config: RiskMonitorConfig | None = None) -> RiskMonitorContainer:
    config = config or load_risk_monitor_config()
    store = RiskJsonStore(config.storage.retention_days)
    state = RiskState(
        history_limit=config.streams.dashboard_history_points,
        dashboard_average_window_secs=config.streams.dashboard_average_window_secs,
    )
    event_stream = JsonlEventStream(config.storage.events_path, store)
    alert_stream = JsonlEventStream(config.storage.alerts_path, store)
    dashboard_stream = LiveEventStream()
    risk_engine = RiskEngine(config)
    alert_dispatcher = AlertDispatcher(config, alert_stream)
    binance_client = BinancePrivateClient(config.binance, config.network, config.streams)
    analysis_client = AnalysisClient(config.analysis)
    monitor = RiskMonitorService(
        config=config,
        state=state,
        store=store,
        event_stream=event_stream,
        dashboard_stream=dashboard_stream,
        alert_dispatcher=alert_dispatcher,
        risk_engine=risk_engine,
        binance_client=binance_client,
        analysis_client=analysis_client,
    )
    return RiskMonitorContainer(
        config=config,
        store=store,
        state=state,
        event_stream=event_stream,
        alert_stream=alert_stream,
        dashboard_stream=dashboard_stream,
        risk_engine=risk_engine,
        alert_dispatcher=alert_dispatcher,
        binance_client=binance_client,
        analysis_client=analysis_client,
        monitor=monitor,
    )


def create_app(container: RiskMonitorContainer | None = None) -> FastAPI:
    container = container or build_container()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await container.monitor.start()
        try:
            yield
        finally:
            await container.close()

    app = FastAPI(
        title="Binance Position Risk Monitor",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.container = container
    app.include_router(router)
    app.include_router(preview_router)

    @app.get("/health")
    async def health():
        metrics = await container.state.metrics_view()
        return {
            "code": 200,
            "msg": "success",
            "data": {
                "status": "ok",
                "service": "position-risk-monitor",
                "started": container.monitor.running,
                "generated_at": ensure_ts(),
                "metrics": metrics,
            },
        }

    return app
