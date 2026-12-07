"""统一事件流路由：一个 SSE 入口，主体是 run 或 plan（D5 ｜ ADR-0010）。

旧的 ``/runs/{id}/events`` 与 ``/plans/{id}/events`` 都收在这里：前端只剩一个订阅函数，
断线重连靠同一套 ``Last-Event-ID`` / ``since`` 游标语义，回放读的是同一套信封。

``GET /streams/{subject}/{id}``          —— SSE，先补历史再挂实时，终态事件后收尾
``GET /streams/{subject}/{id}/history``  —— 一次性历史（脚本/审计用，不占连接）
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db.base import session_scope
from app.db.models import Plan, Run
from app.engine import stream

router = APIRouter()

_SUBJECT_MODELS = {"run": Run, "plan": Plan}

_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


def _model_for(subject: str):
    model = _SUBJECT_MODELS.get(subject)
    if model is None:
        raise HTTPException(404, f"未知事件主体：{subject}（只认 {', '.join(stream.SUBJECTS)}）")
    return model


def _ensure_exists(subject: str, subject_id: str) -> None:
    model = _model_for(subject)
    with session_scope() as s:
        if s.get(model, subject_id) is None:
            raise HTTPException(404, f"{subject} 不存在：{subject_id}")


@router.get("/streams/{subject}/{subject_id}/history")
def stream_history(subject: str, subject_id: str, since: int = 0, limit: int = 2000) -> dict:
    _ensure_exists(subject, subject_id)
    return {
        "subject": subject,
        "subject_id": subject_id,
        "items": stream.read(subject, subject_id, since, limit),
    }


@router.get("/streams/{subject}/{subject_id}")
async def stream_events(subject: str, subject_id: str, request: Request) -> StreamingResponse:
    _ensure_exists(subject, subject_id)
    raw = request.headers.get("last-event-id") or request.query_params.get("since") or "0"
    try:
        since = max(0, int(raw))
    except (TypeError, ValueError):
        since = 0

    async def generator():
        async for event in stream.follow(subject, subject_id, since):
            if await request.is_disconnected():
                return
            yield stream.sse_format(event)

    return StreamingResponse(generator(), media_type="text/event-stream", headers=_HEADERS)
