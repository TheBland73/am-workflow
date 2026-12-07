"""事件面：单条事件详情。

SSE 与历史都收进了统一入口 ``app/api/streams.py``（``/streams/run/{id}``，ADR-0010），
这里只剩按主键取一条（前端从日志里点一条事件时用）。
"""

from __future__ import annotations

from fastapi import HTTPException

from app.db.base import session_scope
from app.db.models import (
    Event,
)

from .common import (
    _iso,
    router,
)


@router.get("/events/{event_id}")
def event_detail(event_id: int) -> dict:
    with session_scope() as s:
        row = s.get(Event, event_id)
        if row is None:
            raise HTTPException(404, "事件不存在")
        return {"id": row.id, "run_id": row.run_id, "seq": row.seq,
                "type": row.type, "node_id": row.node_id,
                "ts": _iso(row.ts), "payload": row.payload_json or {}}
