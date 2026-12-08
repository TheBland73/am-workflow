"""控制面：停止、暂停、恢复。"""

from __future__ import annotations

from fastapi import HTTPException

from app.db.base import session_scope
from app.db.models import (
    Run,
)
from app.engine.events import (
    EVENT_RUN_PAUSED,
    EVENT_RUN_RESUMED,
    emit,
)
from app.engine.orchestrator import orchestrator

from .run_payload import (
    router,
)


@router.post("/runs/{run_id}/stop")
async def stop_run(run_id: str) -> dict:
    await orchestrator.stop(run_id)
    return {"id": run_id, "status": "stopped"}


@router.post("/runs/{run_id}/pause")
async def pause_run(run_id: str) -> dict:
    """暂停运行：只把状态改成 paused，正在跑的节点照旧跑完。

    调度器在节点边界轮询这个状态，所以暂停不会强杀节点，也不会丢事件。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        if run.status != "running":
            raise HTTPException(409, f"只有运行中的 run 能暂停，当前状态是 {run.status}")
        run.status = "paused"
    await emit(run_id, EVENT_RUN_PAUSED, None, {"reason": "用户暂停"})
    return {"id": run_id, "status": "paused"}


@router.post("/runs/{run_id}/resume")
async def resume_run(run_id: str) -> dict:
    """继续暂停中的运行；暂停期间改过图，这里恢复调度。"""
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        if run.status != "paused":
            raise HTTPException(409, f"只有已暂停的 run 能继续，当前状态是 {run.status}")
        run.status = "running"
    await emit(run_id, EVENT_RUN_RESUMED, None, {"reason": "用户继续"})
    # 进程重启后暂停的 run 没有调度协程，靠 kick 把它重新拉起来。
    orchestrator.kick(run_id)
    return {"id": run_id, "status": "running"}
