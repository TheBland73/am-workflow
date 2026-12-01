"""事件面：SSE 推送、历史、单条详情。"""

from __future__ import annotations

import asyncio

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db.base import session_scope
from app.db.models import (
    Event,
    Run,
)
from app.engine.events import (
    bus,
    load_events,
    sse_format,
)

from .common import (
    _iso,
    router,
)


@router.post("/runs/{run_id}/events")
async def noop() -> None:  # pragma: no cover - 占位，避免误用 POST
    raise HTTPException(405, "请使用 GET /runs/{run_id}/events")


@router.get("/runs/{run_id}/events")
async def stream_events(run_id: str, request: Request) -> StreamingResponse:
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "run 不存在")
    since = 0
    raw_since = request.headers.get("last-event-id") or request.query_params.get("since") or "0"
    try:
        since = int(raw_since)
    except ValueError:
        since = 0

    queue = bus.subscribe(run_id)

    async def generator():
        try:
            for event in load_events(run_id, since):
                yield sse_format(event)
                if event["type"] in ("run_finished", "run_error", "run_stopped"):
                    return
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except (asyncio.TimeoutError, TimeoutError):
                    yield ": ping\n\n"
                    continue
                yield sse_format(event)
                if event["type"] in ("run_finished", "run_error", "run_stopped"):
                    return
        finally:
            bus.unsubscribe(run_id, queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


@router.get("/runs/{run_id}/events/history")
def event_history(run_id: str, since: int = 0, limit: int = 2000) -> dict:
    return {"items": load_events(run_id, since, limit)}


@router.get("/events/{event_id}")
def event_detail(event_id: int) -> dict:
    with session_scope() as s:
        row = s.get(Event, event_id)
        if row is None:
            raise HTTPException(404, "事件不存在")
        return {"id": row.id, "run_id": row.run_id, "seq": row.seq,
                "type": row.type, "node_id": row.node_id,
                "ts": _iso(row.ts), "payload": row.payload_json or {}}
