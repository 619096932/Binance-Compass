from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from ..config import save_editable_config, sanitize_predict_settings
from .schemas import ConfigPatchRequest, PredictBatchRequest, success_response


router = APIRouter(prefix="/api/v1")


def get_container(request: Request):
    return request.app.state.container


@router.get("/rating/regime")
async def get_market_regime(container=Depends(get_container)):
    regime = await container.rating_service.get_regime()
    return success_response(regime)


@router.get("/rating/leaderboard")
async def get_rating_leaderboard(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=10, ge=1, le=1000),
    sort_col: str = Query(default="score"),
    sort_desc: bool = Query(default=True),
    filter: str = Query(default="all"),
    symbols: str | None = Query(default=None),
    container=Depends(get_container),
):
    data = await container.rating_service.get_leaderboard(
        page=page,
        size=size,
        sort_col=sort_col,
        sort_desc=sort_desc,
        signal_filter=filter,
        symbols=_parse_symbols_query(symbols),
    )
    return success_response(data)


@router.post("/predict/batch")
async def post_predict_batch(payload: PredictBatchRequest, container=Depends(get_container)):
    if not payload.symbols:
        raise HTTPException(status_code=400, detail="symbols 不能为空")
    if not payload.intervals:
        raise HTTPException(status_code=400, detail="intervals 不能为空")
    task_id = container.log_service.new_task_id("predict_batch")
    results = await container.prediction_service.predict_batch(
        payload.symbols,
        payload.intervals,
        task_id=task_id,
        task_type="predict_batch",
        source="manual_api",
    )
    response = success_response([item.to_public_dict() for item in results])
    response["meta"] = {"task_id": task_id}
    return response


@router.get("/logs/recent")
async def get_recent_logs(
    limit: int = Query(default=120, ge=0, le=500),
    task_id: str | None = Query(default=None),
    task_type: str | None = Query(default=None),
    source: str | None = Query(default=None),
    container=Depends(get_container),
):
    data = await container.log_service.recent(limit=limit, task_id=task_id, task_type=task_type, source=source)
    return success_response(data)


@router.get("/logs/stream")
async def stream_logs(
    task_id: str | None = Query(default=None),
    task_type: str | None = Query(default=None),
    source: str | None = Query(default=None),
    limit: int = Query(default=60, ge=0, le=300),
    container=Depends(get_container),
):
    generator = container.log_service.stream(task_id=task_id, task_type=task_type, source=source, limit=limit)
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/config")
async def get_config(container=Depends(get_container)):
    return success_response(container.config.editable_dict())


@router.put("/config")
async def put_config(payload: ConfigPatchRequest, container=Depends(get_container)):
    if payload.rating:
        for key, value in payload.rating.model_dump(exclude_none=True).items():
            setattr(container.config.rating, key, value)
    if payload.predict:
        for key, value in payload.predict.model_dump(exclude_none=True).items():
            setattr(container.config.predict, key, value)
        sanitize_predict_settings(container.config.predict)
        container.prediction_service.cleanup_invalid_profiles()
        await container.prediction_service.cleanup_invalid_prediction_history()
    save_editable_config(container.config)
    return success_response(msg="Config updated successfully")


def _parse_symbols_query(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    normalized = raw.replace(",", " ").replace("\n", " ").replace("\t", " ")
    symbols: list[str] = []
    for token in normalized.split():
        symbol = token.strip().upper()
        if not symbol:
            continue
        if not symbol.endswith("USDT"):
            symbol = f"{symbol}USDT"
        symbols.append(symbol)
    unique = sorted(set(symbols))
    return unique or None
