"""运行清单面：最近运行、失败运行。"""

from __future__ import annotations

from fastapi import HTTPException

from app.db.base import session_scope
from app.db.models import Node, NodeAttempt, Run

from .common import (
    DEFAULT_LIMIT,
    FAILED_STATUS,
    RUN_STATUSES,
    _iso,
    _limit,
    _ms,
    _window,
    router,
)
from .cost import (
    _attempt_rows,
    _cost,
    _priced_model_ids,
    _prices,
    _tokens_by_run,
)
from .counts import (
    _node_counts,
    _task_counts,
)


def _run_items(s, runs: list[Run], *, with_nodes: bool = True) -> list[dict]:
    """把 Run 行批量补齐 token / 成本 / 节点与任务进度（全部是 group by，无 N+1）。"""
    if not runs:
        return []
    run_ids = [run.id for run in runs]
    tokens = _tokens_by_run(s, run_ids=run_ids)
    prices = _prices(s)
    attempt_rows = _attempt_rows(s, run_ids=run_ids)
    priced_ids = _priced_model_ids(attempt_rows, prices)
    cost_by_run: dict[str, float] = {}
    priced_runs: set[str] = set()
    for model_id, run_id, tin, tout, _count in attempt_rows:
        key = int(model_id) if model_id is not None else None
        if key in priced_ids:
            priced_runs.add(str(run_id))
        cost_by_run[str(run_id)] = cost_by_run.get(str(run_id), 0.0) + _cost(
            int(tin), int(tout), prices.get(key) if key is not None else None,
        )
    nodes = _node_counts(s, run_ids) if with_nodes else {}
    tasks = _task_counts(s, run_ids) if with_nodes else {}

    items = []
    for run in runs:
        tin, tout = tokens.get(run.id, (0, 0))
        node_stat = nodes.get(run.id, {"total": 0, "done": 0})
        task_stat = tasks.get(run.id, {"total": 0, "done": 0})
        items.append({
            "id": run.id,
            "idea": run.idea_text,
            "status": run.status,
            "current_phase": run.current_phase,
            "created_at": _iso(run.created_at),
            "finished_at": _iso(run.finished_at),
            "duration_ms": _ms(run.created_at, run.finished_at),
            "tokens_in": tin,
            "tokens_out": tout,
            "total_tokens": tin + tout,
            "cost": round(cost_by_run.get(run.id, 0.0), 8),
            "cost_available": str(run.id) in priced_runs,
            "nodes_total": node_stat["total"],
            "nodes_done": node_stat["done"],
            "tasks_total": task_stat["total"],
            "tasks_done": task_stat["done"],
            "error": (run.error or "")[:500] or None,
        })
    return items


@router.get("/analytics/recent-runs")
def analytics_recent_runs(
    days: int = 7, start: str | None = None, end: str | None = None,
    limit: int = DEFAULT_LIMIT, status: str | None = None,
) -> dict:
    """最近运行记录。`status` 可选，用于和状态分布图联动。"""
    window = _window(days, start, end)
    limit = _limit(limit)
    if status and status not in RUN_STATUSES:
        raise HTTPException(400, f"status 只支持 {list(RUN_STATUSES)}，收到 {status!r}")
    with session_scope() as s:
        query = s.query(Run).filter(
            Run.created_at >= window["start"], Run.created_at < window["end"],
        )
        if status:
            query = query.filter(Run.status == status)
        runs = query.order_by(Run.created_at.desc()).limit(limit).all()
        items = _run_items(s, runs)
    return {"window": window["payload"], "limit": limit, "status": status, "items": items}


@router.get("/analytics/failed-runs")
def analytics_failed_runs(
    days: int = 7, start: str | None = None, end: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    """失败运行及其失败节点/错误摘要（数据取自 run.error 与 node_attempts.error）。"""
    window = _window(days, start, end)
    limit = _limit(limit)
    with session_scope() as s:
        runs = (
            s.query(Run)
            .filter(
                Run.status == FAILED_STATUS,
                Run.created_at >= window["start"],
                Run.created_at < window["end"],
            )
            .order_by(Run.created_at.desc())
            .limit(limit)
            .all()
        )
        run_ids = [run.id for run in runs]
        failed_nodes: list[Node] = []
        attempts: list[NodeAttempt] = []
        if run_ids:
            failed_nodes = (
                s.query(Node)
                .filter(Node.run_id.in_(run_ids), Node.status == "failed")
                .order_by(Node.order_index.asc(), Node.id.asc())
                .all()
            )
            node_ids = [node.id for node in failed_nodes]
            if node_ids:
                attempts = (
                    s.query(NodeAttempt)
                    .filter(NodeAttempt.node_id.in_(node_ids))
                    .order_by(NodeAttempt.node_id.asc(), NodeAttempt.attempt_no.asc())
                    .all()
                )
        latest: dict[int, NodeAttempt] = {}
        for attempt in attempts:
            latest[attempt.node_id] = attempt
        node_by_run: dict[str, Node] = {}
        for node in failed_nodes:
            node_by_run.setdefault(node.run_id, node)

        items = []
        for run in runs:
            node = node_by_run.get(run.id)
            attempt = latest.get(node.id) if node is not None else None
            node_error = (attempt.error or "") if attempt else ""
            run_error = run.error or ""
            summary = (run_error or node_error or "运行失败，未记录错误信息").strip()
            items.append({
                "id": run.id,
                "idea": run.idea_text,
                "status": run.status,
                "current_phase": run.current_phase,
                "created_at": _iso(run.created_at),
                "finished_at": _iso(run.finished_at),
                "failed_at": _iso(run.finished_at) or _iso(attempt.finished_at if attempt else None),
                "error": summary[:500],
                "error_truncated": len(summary) > 500,
                "node_key": node.node_key if node is not None else None,
                "node_name": node.name if node is not None else None,
                "node_phase": node.phase if node is not None else None,
                "node_error": (node_error[:500] or None),
            })
    return {"window": window["payload"], "limit": limit, "items": items}
