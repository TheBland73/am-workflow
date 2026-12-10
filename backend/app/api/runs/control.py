"""控制面：停止、暂停、恢复，以及 S13 的 nudge / reopen / gate-mode / evidence 导出。"""

from __future__ import annotations

import json

from fastapi import HTTPException

from app import storage
from app.api.schemas import GateModePatch
from app.db.base import session_scope
from app.db.models import Gate, Run
from app.engine import gate_ledger
from app.engine.events import (
    EVENT_RUN_PAUSED,
    EVENT_RUN_RESUMED,
    emit,
)
from app.engine.orchestrator import orchestrator
from app.engine.run_status import set_run_status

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
        # 统一走 set_run_status：给数据库留条件 UPDATE，别用读到的旧对象覆盖并发写。
        if not set_run_status(s, run_id, "paused"):
            raise HTTPException(409, "run 状态已变化，暂停未生效")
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
        # 恢复必须绕过 keep_paused 过滤，否则条件 UPDATE 会把 paused 本身挡掉。
        if not set_run_status(s, run_id, "running", keep_paused=False):
            raise HTTPException(409, "run 状态已变化，恢复未生效")
    await emit(run_id, EVENT_RUN_RESUMED, None, {"reason": "用户继续"})
    # 进程重启后暂停的 run 没有调度协程，靠 kick 把它重新拉起来。
    orchestrator.kick(run_id)
    return {"id": run_id, "status": "running"}


@router.post("/runs/{run_id}/nudge")
async def nudge_run(run_id: str) -> dict:
    """立即触发一次调度 tick（不排队、不写状态）。"""
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "run 不存在")
    orchestrator.kick(run_id)
    return {"id": run_id, "nudged": True}


@router.post("/runs/{run_id}/gate-mode")
def set_gate_mode(run_id: str, payload: GateModePatch) -> dict:
    """写 run.config_json.control.gate_mode：auto / model / human。"""
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        config = dict(run.config_json or {})
        control = dict(config.get("control") or {})
        control["gate_mode"] = payload.mode
        config["control"] = control
        run.config_json = config
    return {"id": run_id, "gate_mode": payload.mode}


@router.post("/gates/{gate_id}/reopen")
async def reopen_gate(gate_id: int, decided_by: str = "human") -> dict:
    """误点撤销：旧门保持已处理，新开一扇 open 门，账本 parent 指回旧决策。"""
    from app.engine.gates import GateError, get_gate, request_gate

    with session_scope() as s:
        old = s.get(Gate, gate_id)
        if old is None:
            raise HTTPException(404, "门不存在")
        if old.status == "open":
            raise HTTPException(409, "门还开着，不需要重开")
        run_id, node_id, parent_decision = old.run_id, old.node_id, old.decision_id
        old_kind, old_meeting = old.kind, old.meeting_id
    try:
        new_gate = request_gate(run_id, node_id, feedback="重新打开确认点")
    except GateError as exc:
        raise HTTPException(400, str(exc)) from exc
    # 会议内确认点重开必须带回 kind/meeting_id，否则会被当成普通工件门，决定无法续开会议。
    if old_kind or old_meeting:
        with session_scope() as s:
            row = s.get(Gate, new_gate["id"])
            if row is not None:
                row.kind, row.meeting_id = old_kind, old_meeting
                gate_ledger.bind_gate(s, row)
                s.flush()
        new_gate = get_gate(new_gate["id"]) or new_gate
    gate_ledger.record_control(
        gate_id=new_gate["id"], action="reopen_gate", actor=decided_by,
        parent_id=parent_decision, payload={"reopened_gate_id": gate_id},
        result={"old_gate_id": gate_id, "new_gate_id": new_gate["id"]})
    await emit(run_id, "gate_requested", node_id, {
        **new_gate, "reason": f"重新打开确认点（原门 {gate_id}）"})
    orchestrator.kick(run_id)
    return {"old_gate_id": gate_id, "gate": new_gate}


def _read_receipts(run_id: str) -> list[dict]:
    directory = storage.run_dir(run_id) / "records" / "acceptance"
    if not directory.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        try:
            items.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            items.append({"file": path.name, "error": "unreadable"})
    return items


@router.get("/runs/{run_id}/evidence")
def export_evidence(run_id: str) -> dict:
    """导出门 + 决策账本 + 验收回执的 JSON 包（控制动作 8）。"""
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "run 不存在")
        gates = [
            {"id": row.id, "node_id": row.node_id, "status": row.status,
             "kind": row.kind, "epoch": int(row.epoch or 0),
             "target_hash": row.target_hash, "decision_id": row.decision_id,
             "feedback": row.feedback, "decided_by": row.decided_by}
            for row in s.query(Gate).filter(Gate.run_id == run_id)
            .order_by(Gate.id.asc()).all()
        ]
    return {
        "run_id": run_id,
        "gates": gates,
        "decisions": gate_ledger.decisions_of_run(run_id),
        "receipts": _read_receipts(run_id),
    }
