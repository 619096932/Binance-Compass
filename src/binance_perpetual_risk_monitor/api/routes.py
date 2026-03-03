from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from .schemas import success_response


router = APIRouter(prefix="/api/v1")


def get_container(request: Request):
    return request.app.state.container


@router.get("/risk/account")
async def get_risk_account(container=Depends(get_container)):
    return success_response(await container.state.account_view())


@router.get("/risk/dashboard")
async def get_risk_dashboard(container=Depends(get_container)):
    return success_response(await container.state.dashboard_view())


@router.get("/risk/positions")
async def get_risk_positions(container=Depends(get_container)):
    return success_response(await container.state.positions_view())


@router.get("/risk/positions/{symbol}")
async def get_risk_position(
    symbol: str,
    position_side: str | None = Query(default=None),
    container=Depends(get_container),
):
    return success_response(await container.state.position_view(symbol, position_side))


@router.get("/risk/metrics")
async def get_risk_metrics(container=Depends(get_container)):
    return success_response(await container.state.metrics_view())


@router.get("/risk/alerts/recent")
async def get_recent_alerts(
    limit: int = Query(default=100, ge=0, le=500),
    container=Depends(get_container),
):
    return success_response(await container.alert_stream.recent(limit=limit))


@router.get("/risk/alerts/stream")
async def stream_alerts(
    limit: int = Query(default=60, ge=0, le=300),
    container=Depends(get_container),
):
    return StreamingResponse(
        container.alert_stream.stream(limit=limit),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/risk/dashboard/stream")
async def stream_dashboard(
    limit: int = Query(default=1, ge=0, le=10),
    container=Depends(get_container),
):
    return StreamingResponse(
        container.dashboard_stream.stream(limit=limit),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/risk/events/recent")
async def get_recent_events(
    limit: int = Query(default=100, ge=0, le=500),
    container=Depends(get_container),
):
    return success_response(await container.event_stream.recent(limit=limit))


@router.get("/risk/events/stream")
async def stream_events(
    limit: int = Query(default=60, ge=0, le=300),
    container=Depends(get_container),
):
    return StreamingResponse(
        container.event_stream.stream(limit=limit),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
