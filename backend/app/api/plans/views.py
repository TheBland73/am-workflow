"""只读视图：阶段、动态、事件流。"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import StreamingResponse

from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanEdge,
    PlanSnapshot,
    PlanTask,
)
from app.engine.plan_bus import plan_bus, sse_format
from app.engine.planner import (
    match_section,
    normalize_node_key,
)

from .common import (
    EFFORT_POINTS,
    _error,
    _iso,
    _section_index,
    router,
)


def _plan_phases(
    plan: Plan,
    tasks: list[PlanTask],
    snapshot: PlanSnapshot | None,
    live_edges: list[tuple[str, str]] | None = None,
) -> dict:
    """按设计阶段（章节）聚合任务，给工作台左栏的阶段列与流程监控用。

    阶段是业务边界的容器（阶段 1、阶段 2……），任务上的 `node_key` 只是
    行为节点标签，写进 `nodes` 计数供节点视图使用，不参与分组。

    `live_edges` 给的是画布上「此刻」的连线（plan_edges 表）。快照里的
    dag_json 是上一次生成时冻结的，用户新连/删掉的边它不知道，所以只要调用方
    能拿到实时边就优先用实时边，快照只在没有实时边时兜底。
    """
    sections = list(plan.sections_json or [])
    critical = set(snapshot.critical_path_json or []) if snapshot else set()
    if live_edges is not None:
        raw_edges = [{"from": src, "to": dst} for src, dst in live_edges]
    else:
        raw_edges = list((snapshot.dag_json or {}).get("edges") or []) if snapshot else []
    buckets: dict[int, dict] = {}
    covered_sections: set[int] = set()
    unassigned: list[str] = []
    loose = len(sections) + 1
    for task in tasks:
        matched = match_section(task.design_section, sections)
        position = _section_index(sections, matched)
        if position is None:
            unassigned.append(task.task_uid)
            position = loose
        else:
            covered_sections.add(position)
        bucket = buckets.get(position)
        if bucket is None:
            if position == loose:
                title, key, line = "未归类", "unmatched", loose
            else:
                section = sections[position]
                title = section.get("title") or f"阶段 {position + 1}"
                key = section.get("key") or f"section-{position}"
                line = position + 1
            bucket = buckets[position] = {
                "index": 0,
                "title": title,
                "key": key,
                "line": line,
                "tasks": [],
                "roles": {},
                "nodes": {},
                "points": 0,
            }
        node_key = normalize_node_key(task.node_key, task.role_key)
        points = EFFORT_POINTS.get((task.effort or "M").upper(), 2)
        bucket["points"] += points
        bucket["roles"][task.role_key] = bucket["roles"].get(task.role_key, 0) + 1
        bucket["nodes"][node_key] = bucket["nodes"].get(node_key, 0) + 1
        bucket["tasks"].append(
            {
                "uid": task.task_uid,
                "title": task.title,
                "role": task.role_key,
                "node_key": node_key,
                "effort": task.effort,
                "priority": task.priority,
                "critical": task.task_uid in critical,
                "deps": list(task.deps_json or []),
            }
        )
    phases = sorted(buckets.values(), key=lambda item: item["line"])
    for index, phase in enumerate(phases, start=1):
        phase["index"] = index
        phase["task_count"] = len(phase["tasks"])
        phase["cross_links"] = 0
    task_phase = {task["uid"]: phase["index"] for phase in phases for task in phase["tasks"]}
    node_by_uid = {
        task.task_uid: normalize_node_key(task.node_key, task.role_key) for task in tasks
    }
    edges = []
    for edge in raw_edges:
        source, target = edge.get("from"), edge.get("to")
        if not source or not target:
            continue
        kind = (
            "critical"
            if source in critical and target in critical
            else "handoff"
            if node_by_uid.get(source) != node_by_uid.get(target)
            else "normal"
        )
        cross = task_phase.get(source) != task_phase.get(target)
        edges.append({"from": source, "to": target, "kind": kind, "cross": cross})
        if cross:
            for uid in (source, target):
                index = task_phase.get(uid)
                if index is not None:
                    phases[index - 1]["cross_links"] += 1
    coverage = (snapshot.coverage_json or {}) if snapshot else {}
    covered = (
        int(coverage["covered"])
        if "covered" in coverage
        else len(covered_sections)
    )
    total_sections = int(coverage["total"]) if "total" in coverage else len(sections)
    return {
        "plan_id": plan.id,
        "product_name": plan.product_name,
        "status": plan.status,
        "total_tasks": len(tasks),
        "phase_count": len(phases),
        "total_sections": total_sections,
        "covered_sections": covered,
        "coverage_ratio": round(covered / total_sections, 3) if total_sections else 0.0,
        "uncovered": list(coverage.get("uncovered") or []),
        "orphan_tasks": unassigned,
        "critical_path": sorted(critical),
        "edges": edges,
        "phases": phases,
    }


@router.get("/plans/{plan_id}/phases")
def get_plan_phases(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        tasks = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id)
            .order_by(PlanTask.order_index.asc(), PlanTask.id.asc())
            .all()
        )
        snapshot = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .first()
        )
        live = (
            s.query(PlanEdge.from_node, PlanEdge.to_node)
            .filter(PlanEdge.plan_id == plan_id)
            .all()
        )
        return _plan_phases(
            plan, tasks, snapshot, [(row[0], row[1]) for row in live]
        )


def _activity_lines(value) -> list[str]:
    """把校验/警告整理成可读字符串。

    旧快照里 errors 可能是 {"code","message","hint","details"} 对象、对象数组或
    纯字符串数组；前端只接受字符串，否则 React 会因渲染对象直接崩溃。
    """
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, dict):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return []

    lines: list[str] = []
    for item in items:
        if isinstance(item, str):
            line = item.strip()
        elif isinstance(item, dict):
            message = str(item.get("message") or item.get("msg") or item.get("code") or "").strip()
            hint = str(item.get("hint") or "").strip()
            uid = str((item.get("details") or {}).get("uid") or "").strip()
            line = f"[{uid}] {message}".strip() if uid else message
            if hint:
                line = f"{line}（{hint}）"
        else:
            line = str(item)
        if line:
            lines.append(line)
    return lines


def _plan_activity(plan: Plan, snapshots: list[PlanSnapshot]) -> dict:
    """把创建 / 生成 / 校验 / 提交 / 归档整理成一条时间线。"""
    items: list[dict] = []

    def add(at, kind, title, detail, **extra):
        if at is None:
            return
        items.append({"at": at, "kind": kind, "title": title, "detail": detail, **extra})

    add(
        plan.created_at,
        "created",
        "创建计划",
        plan.product_name,
        errors=[],
        warnings=[],
    )
    for snapshot in snapshots:
        validation = snapshot.validation_json or {}
        metrics = snapshot.metrics_json or {}
        coverage = snapshot.coverage_json or {}
        errors = _activity_lines(validation.get("errors"))
        warnings = _activity_lines(validation.get("warnings"))
        kind = "generate" if snapshot.version == 1 and plan.raw_output else "validate"
        detail = f"{metrics.get('task_count', 0)} 任务 · {metrics.get('wave_count', 0)} 波"
        if coverage:
            detail += f" · 覆盖 {coverage.get('covered', 0)}/{coverage.get('total', 0)} 章节"
        add(
            snapshot.created_at,
            kind,
            "生成任务" if kind == "generate" else f"校验 v{snapshot.version}",
            detail,
            version=snapshot.version,
            ok=bool(validation.get("ok")),
            errors=errors[:6],
            warnings=warnings[:6],
            stats={
                "tasks": int(metrics.get("task_count") or 0),
                "sections": int(coverage.get("total") or 0),
                "covered": int(coverage.get("covered") or 0),
                "points": int(metrics.get("total_points") or 0),
            },
        )
    if plan.run_id or plan.status in {"committed", "archived"}:
        add(
            plan.updated_at,
            "commit",
            "提交计划",
            "创建运行并锁定计划" if plan.run_id else "仅保存，未创建运行",
            run_id=plan.run_id,
            errors=[],
            warnings=[],
        )
    if plan.status == "archived":
        add(plan.updated_at, "archive", "归档计划", "计划已归档，只读", errors=[], warnings=[])
    items.sort(key=lambda item: item["at"], reverse=True)
    for item in items:
        item["at"] = _iso(item["at"])
    return {"plan_id": plan.id, "items": items}


@router.get("/plans/{plan_id}/activity")
def get_plan_activity(plan_id: str, limit: int = 50) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        snapshots = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return _plan_activity(plan, snapshots)


@router.get("/plans/{plan_id}/events")
async def plan_events(plan_id: str, request: Request) -> StreamingResponse:
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "计划不存在")

    async def generator():
        yield ": connected\n\n"
        try:
            async for event in plan_bus.subscribe(plan_id):
                if await request.is_disconnected():
                    break
                yield sse_format(event)
                if event["type"] in {"plan_generated", "plan_failed"}:
                    break
        finally:
            pass

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
