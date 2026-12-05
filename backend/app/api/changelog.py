"""变更日志的读取接口：`/changelogs` 一张表，两个过滤条件。

写入不在这里：工作流内部（编译、提交、节点、门、会议）直接调
`app.engine.changelog.record`，读端只做过滤与排序，避免「日志靠 API 补记」
这种会漏掉分支的写法。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.db.base import session_scope
from app.engine import changelog

router = APIRouter(tags=["changelog"])


@router.get("/changelogs")
def list_changelogs(
    run_id: str | None = None,
    plan_id: str | None = None,
    limit: int = 200,
) -> dict:
    """按需取变更：给 run 就是这次运行的时间线，给 plan 就是这份编排的历史。"""
    with session_scope() as s:
        rows = changelog.entries(s, run_id=run_id, plan_id=plan_id, limit=limit)
        items = [
            {
                "id": row.id,
                "run_id": row.run_id,
                "plan_id": row.plan_id,
                "kind": row.kind,
                "action": row.action,
                "title": row.title,
                "ref": row.ref,
                "detail": row.detail,
                "actor": row.actor,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    return {"total": len(items), "items": items}
