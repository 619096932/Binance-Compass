from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .analytics.prediction_service import PredictionService
from .analytics.rating_service import RatingService
from .api.preview import router as preview_router
from .api.routes import router
from .api.schemas import success_response
from .clients.binance import BinanceClientError, BinanceFuturesClient
from .config import AppConfig, load_app_config
from .execution_logs import ExecutionLogService
from .scheduler import BackgroundScheduler
from .storage.jsonl_store import JsonlStore


@dataclass
class ServiceContainer:
    config: AppConfig
    store: JsonlStore
    log_service: ExecutionLogService
    client: BinanceFuturesClient
    prediction_service: PredictionService
    rating_service: RatingService
    scheduler: BackgroundScheduler


def build_container() -> ServiceContainer:
    config = load_app_config()
    config.ensure_directories()
    store = JsonlStore(config.storage.retention_days)
    log_service = ExecutionLogService(config, store)
    client = BinanceFuturesClient(config, store)
    prediction_service = PredictionService(config, store, client, log_service=log_service)
    rating_service = RatingService(config, store, client, prediction_service, log_service=log_service)
    scheduler = BackgroundScheduler(config, store, rating_service, prediction_service, log_service=log_service)
    return ServiceContainer(
        config=config,
        store=store,
        log_service=log_service,
        client=client,
        prediction_service=prediction_service,
        rating_service=rating_service,
        scheduler=scheduler,
    )


def create_app() -> FastAPI:
    container = build_container()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = container
        await container.scheduler.start()
        yield
        await container.scheduler.stop()

    app = FastAPI(
        title="Binance Perpetual Futures Rating Service",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    app.include_router(preview_router)

    @app.exception_handler(BinanceClientError)
    async def handle_binance_error(request: Request, exc: BinanceClientError):
        return JSONResponse(status_code=502, content=success_response(msg=str(exc), code=500))

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code, content=success_response(msg=str(exc.detail), code=exc.status_code))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        return JSONResponse(status_code=500, content=success_response(msg=str(exc), code=500))

    @app.get("/health")
    async def health():
        return success_response({"status": "ok"})

    return app
