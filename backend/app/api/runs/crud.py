"""运行本体：建立、列表、详情。"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func

from app.artifacts.store import (
    list_artifacts,
)
from app.db.base import session_scope
from app.db.models import (
    Event,
    Gate,
    Node,
    NodeAttempt,
    Run,
    Task,
    Workflow,
)
from app.engine.cost import per_node_usage
from app.engine.doc_read import task_rows as doc_task_rows
from app.engine.gates import gate_payload
from app.engine.templates import (
    phase_names,
)

from .common import (
    _iso,
    _run_dict,
    router,
)


@router.get("/runs")
def list_runs(limit: int = 50) -> dict:
    with session_scope() as s:
        runs = s.query(Run).order_by(Run.created_at.desc()).limit(limit).all()
        items = []
        for run in runs:
            total = s.query(func.count(Node.id)).filter(Node.run_id == run.id).scalar() or 0
            done = (
                s.query(func.count(Node.id))
                .filter(Node.run_id == run.id, Node.status.in_(["done", "skipped"]))
                .scalar()
                or 0
            )
            items.append({**_run_dict(run), "nodes_total": total, "nodes_done": done})
        return {"items": items}


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        wf = s.get(Workflow, run.workflow_id)
        nodes = (
            s.query(Node).filter(Node.run_id == run_id)
            .order_by(Node.order_index.asc(), Node.id.asc()).all()
        )
        attempts = {
            node_id: count
            for node_id, count in (
                s.query(NodeAttempt.node_id, func.count(NodeAttempt.id))
                .join(Node, Node.id == NodeAttempt.node_id)
                .filter(Node.run_id == run_id)
                .group_by(NodeAttempt.node_id)
                .all()
            )
        }
        latest_attempts: dict[int, NodeAttempt] = {}
        for attempt in (
            s.query(NodeAttempt)
            .join(Node, Node.id == NodeAttempt.node_id)
            .filter(Node.run_id == run_id)
            .order_by(NodeAttempt.node_id.asc(), NodeAttempt.attempt_no.asc())
            .all()
        ):
            latest_attempts[attempt.node_id] = attempt
        tasks = s.query(Task).filter(Task.run_id == run_id).order_by(Task.wave, Task.id).all()
        # 库行先拍平成 dict：task.md 的读取要在事务关掉之后做（单连接池），
        # 文档优先、库行补执行态，见 app/engine/doc_read.py。
        db_tasks = [
            {
                "task_uid": t.task_uid, "title": t.title, "deps": list(t.deps_json or []),
                "design_section": t.design_section, "test_cases": list(t.test_cases_json or []),
                "assignee": t.assignee_json or {}, "wave": t.wave, "status": t.status,
                "node_key": t.node_key or "dev",
            }
            for t in tasks
        ]
        gates = s.query(Gate).filter(Gate.run_id == run_id).order_by(Gate.id.desc()).all()
        event_stats = (
            s.query(
                func.count(Event.id),
                func.count(func.distinct(Event.type)),
                func.count(Event.id).filter(Event.type == "node_tool_call"),
            )
            .filter(Event.run_id == run_id)
            .one()
        )
        usage = (
            s.query(func.coalesce(func.sum(NodeAttempt.tokens_in), 0),
                     func.coalesce(func.sum(NodeAttempt.tokens_out), 0))
            .join(Node, Node.id == NodeAttempt.node_id)
            .filter(Node.run_id == run_id)
            .one()
        )
        node_rows = []
        for n in nodes:
            attempt = latest_attempts.get(n.id)
            node_rows.append({
                "id": n.id, "node_key": n.node_key, "type": n.type, "name": n.name,
                "phase": n.phase, "status": n.status, "assignee": n.assignee_json or {},
                "deps": list(n.deps_json or []), "wave": n.wave,
                "max_attempts": n.max_attempts, "attempts": attempts.get(n.id, 0),
                "config": n.config_json or {},
                "attempt": {
                    "attempt_no": attempt.attempt_no,
                    "status": attempt.status,
                    "started_at": _iso(attempt.started_at),
                    "finished_at": _iso(attempt.finished_at),
                    "tokens_in": int(attempt.tokens_in or 0),
                    "tokens_out": int(attempt.tokens_out or 0),
                    "error": attempt.error,
                } if attempt else None,
            })
        # 与 request_gate 共用同一份 payload：刷新/重载后卡片仍能拿到 title/description
        # （方案确认门的 description 含讨论未决项）。
        gate_rows = [gate_payload(s, g) for g in gates]
        definition = dict(wf.definition_json or {}) if wf else {}
        names = phase_names(definition)
        phases = [
            item["key"] if isinstance(item, dict) else str(item)
            for item in definition.get("phases", [])
        ]
        tokens_in, tokens_out = int(usage[0] or 0), int(usage[1] or 0)
        remaining = int(run.budget_tokens or 0)
        snapshot = {
            "run": {
                **_run_dict(run),
                # 与 list_runs 同口径：skipped 视为已处理
                "nodes_total": len(nodes),
                "nodes_done": sum(1 for n in nodes if n.status in {"done", "skipped"}),
            },
            "workflow": {"key": wf.template_key if wf else "", "name": wf.name if wf else "",
                         "phases": phases},
            "phase_names": names,
            "nodes": node_rows,
            "tasks": [],
            "gates": gate_rows,
            "usage": {
                "tokens_in": tokens_in, "tokens_out": tokens_out,
                "total": tokens_in + tokens_out,
                "remaining": max(0, remaining),
                "budget": tokens_in + tokens_out + max(0, remaining),
            },
            "stats": {
                "events": int(event_stats[0] or 0),
                "event_types": int(event_stats[1] or 0),
                "tool_calls": int(event_stats[2] or 0),
            },
        }
    # 单连接池：工件读取必须在上面的事务关闭之后，避免嵌套占用连接。
    snapshot["artifacts"] = list_artifacts(run_id)
    # 任务表同理：以 task.md 为真源，文档缺失/残缺时才用库行，响应结构不变。
    snapshot["tasks"] = list(doc_task_rows(run_id, db_tasks))
    # 每节点成本（P1-4）：只新增 per_node，原有 tokens_* / total / budget 一个字段都不动；
    # 它与上面的 tokens_in/tokens_out 同源，sum(per_node) 与 usage.used 精确相等。
    snapshot["usage"]["per_node"] = per_node_usage(run_id)
    return snapshot
