"""编排工作台 API（ORCH-01）：Plan / 生成 / 校验 / 编辑 / 快照 / 提交。"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.schemas import (
    PlanCommit,
    PlanCreate,
    PlanDep,
    PlanLayout,
    PlanNodeCreate,
    PlanNodePatch,
    PlanTaskCreate,
    PlanTaskPatch,
)
from app.artifacts.store import latest_artifact, parse_front_matter, read_artifact, write_artifact
from app.config import settings
from app.db.base import session_scope
from app.db.models import (
    ModelEntry,
    Node,
    Plan,
    PlanEdge,
    PlanNode,
    PlanSnapshot,
    PlanTask,
    PlanTaskVersion,
    Run,
    Task,
    Workflow,
    new_run_id,
    utcnow,
)
from app.engine.graph import compute_waves
from app.engine.orchestrator import orchestrator
from app.engine.plan_bus import plan_bus, sse_format
from app.engine.plan_generation import generate_plan
from app.engine.planner import (
    extract_sections,
    find_cycle,
    match_section,
    normalize_node_key,
    validate_plan,
)
from app.engine import plan_compile, plan_nodes, task_versions
from app.engine import team as team_engine
from app.engine.versioning import definition_hash

router = APIRouter(tags=["plans"])

_TASKS: set[asyncio.Task] = set()


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _error(status: int, code: str, message: str, hint: str = "", **details):
    return HTTPException(
        status_code=status,
        detail={"code": code, "message": message, "hint": hint, "details": details},
    )


def _task_dict(task: PlanTask) -> dict:
    return {
        "id": task.id,
        "task_uid": task.task_uid,
        "title": task.title,
        "description": task.description,
        "deps": list(task.deps_json or []),
        "design_section": task.design_section,
        "acceptance": list(task.acceptance_json or []),
        "role_key": task.role_key,
        "node_key": task.node_key or task.role_key or "dev",
        "effort": task.effort,
        "priority": task.priority,
        "order_index": task.order_index,
        "version": int(task.version or 1),
        "version_label": task_versions.task_label(task),
        "node_uid": task.node_uid or None,
    }


def _snapshot_dict(snapshot: PlanSnapshot | None, include_tasks: bool = False) -> dict | None:
    if snapshot is None:
        return None
    data = {
        "version": snapshot.version,
        "metrics": snapshot.metrics_json or {},
        "waves": snapshot.waves_json or {},
        "critical_path": list(snapshot.critical_path_json or []),
        "dag": snapshot.dag_json or {},
        "coverage": snapshot.coverage_json or {},
        "validation": snapshot.validation_json or {},
        "is_valid": snapshot.is_valid,
        "definition_hash": snapshot.definition_hash,
        "published_at": _iso(snapshot.published_at),
        "created_at": _iso(snapshot.created_at),
    }
    if include_tasks:
        data["tasks"] = list(snapshot.tasks_json or [])
    return data


def _plan_dict(plan: Plan) -> dict:
    return {
        "id": plan.id,
        "product_name": plan.product_name,
        "source_type": plan.source_type,
        "source_ref": plan.source_ref,
        "status": plan.status,
        "model_id": plan.model_id,
        "error": plan.error,
        "run_id": plan.run_id,
        "created_at": _iso(plan.created_at),
        "updated_at": _iso(plan.updated_at),
    }


def _load_plan(plan_id: str) -> dict:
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
        model_name = None
        if plan.model_id:
            model = s.get(ModelEntry, plan.model_id)
            model_name = (model.display_name or model.model_name) if model else None
        published = (
            s.query(PlanSnapshot)
            .filter(
                PlanSnapshot.plan_id == plan_id,
                PlanSnapshot.published_at.isnot(None),
            )
            .order_by(PlanSnapshot.published_at.desc())
            .first()
        )
        return {
            "plan": {
                **_plan_dict(plan),
                "design_text": plan.design_text,
                "raw_output": plan.raw_output,
                "model_name": model_name,
                "sections": list(plan.sections_json or []),
                "budget_tokens": settings.default_budget_tokens,
                "layout": dict(plan.layout_json or {}),
                # 发布态：这一版被冻结成运行时的版本号与指纹；未发布为 None
                "published_version": published.version if published else None,
                "published_at": _iso(published.published_at) if published else None,
                "definition_hash": published.definition_hash if published else None,
            },
            "tasks": [_task_dict(task) for task in tasks],
            "snapshot": _snapshot_dict(snapshot),
        }


@router.post("/plans", status_code=201)
def create_plan(payload: PlanCreate) -> dict:
    if payload.source_type not in {"artifact", "upload", "text"}:
        raise _error(400, "source_type", "来源类型必须是 artifact/upload/text")
    design_text = (payload.design_text or "").strip()
    source_ref = payload.source_ref
    if payload.source_type == "artifact":
        if not source_ref:
            raise _error(400, "source_ref", "从工件导入时必须提供 run_id:kind")
        run_id, _, kind = source_ref.partition(":")
        kind = kind or "design"
        record = latest_artifact(run_id, kind)
        if record is None:
            raise _error(400, "artifact_missing", "没有找到可用的设计工件")
        raw = read_artifact(run_id, kind) or ""
        _, design_text = parse_front_matter(raw)
        design_text = design_text.strip()
    if len(design_text) < 200:
        raise _error(400, "design_too_short", "设计规格至少需要 200 字", "粘贴完整设计文档，或从已完成的运行导入 design 工件。")
    plan_id = new_run_id()
    sections = extract_sections(design_text)
    if not sections:
        raise _error(400, "no_sections", "设计规格中没有识别到 Markdown 章节", "用 `## 1 模块划分` 这样的编号标题组织设计。")
    with session_scope() as s:
        s.add(
            Plan(
                id=plan_id,
                product_name=payload.product_name.strip(),
                source_type=payload.source_type,
                source_ref=source_ref,
                design_text=design_text,
                sections_json=sections,
                status="draft",
            )
        )
    return _load_plan(plan_id)


@router.get("/plans")
def list_plans(status: str | None = None, limit: int = 50) -> dict:
    with session_scope() as s:
        query = s.query(Plan)
        if status:
            query = query.filter(Plan.status == status)
        plans = query.order_by(Plan.updated_at.desc()).limit(limit).all()
        items = []
        for plan in plans:
            count = (
                s.query(func.count(PlanTask.id))
                .filter(PlanTask.plan_id == plan.id)
                .scalar()
                or 0
            )
            snapshot = (
                s.query(PlanSnapshot)
                .filter(PlanSnapshot.plan_id == plan.id)
                .order_by(PlanSnapshot.version.desc())
                .first()
            )
            items.append(
                {
                    **_plan_dict(plan),
                    "task_count": count,
                    "metrics": (snapshot.metrics_json if snapshot else {}) or {},
                }
            )
        return {"items": items}


EFFORT_POINTS = {"S": 1, "M": 2, "L": 3, "XL": 5}


def _section_index(sections: list[dict], section: dict | None) -> int | None:
    if section is None:
        return None
    for index, item in enumerate(sections):
        if item is section:
            return index
        if item.get("key") == section.get("key") and item.get("line") == section.get("line"):
            return index
    return None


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


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str) -> dict:
    return _load_plan(plan_id)


@router.post("/plans/{plan_id}/generate", status_code=202)
async def start_generation(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        # 重新生成会把任务图整个换掉，运行中的图同样锁住
        _ensure_plan_structure_editable(s, plan)
        if plan.status == "generating":
            raise _error(409, "generating", "该计划正在生成，请等待完成")
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能重新生成")
        plan.status = "generating"
        plan.error = None
        plan.updated_at = utcnow()
    task = asyncio.create_task(generate_plan(plan_id))
    _TASKS.add(task)
    task.add_done_callback(lambda finished: _reap_plan_task(plan_id, finished))
    return {"id": plan_id, "status": "generating"}


def _reap_plan_task(plan_id: str, task: asyncio.Task) -> None:
    """后台生成任务的收尾：异常不能把计划永久留在 generating。

    `generate_plan` 内部已按分支写好失败态，这里只兜住漏出的异常（例如落库报错）。
    """
    _TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is None:
        return
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is not None and plan.status == "generating":
            plan.status = "failed"
            plan.error = f"计划生成中断：{error}"[:2000]
            plan.updated_at = utcnow()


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


@router.post("/plans/{plan_id}/cancel")
async def cancel_plan(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status == "generating":
            plan.status = "draft"
            plan.error = "已取消生成"
            plan.updated_at = utcnow()
    await plan_bus.publish(plan_id, "plan_failed", {"plan_id": plan_id, "error": "已取消"})
    return _load_plan(plan_id)


@router.post("/plans/{plan_id}/validate")
def validate_plan_endpoint(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能再次校验")
        rows = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id)
            .order_by(PlanTask.order_index.asc(), PlanTask.id.asc())
            .all()
        )
        if not rows:
            raise _error(400, "no_tasks", "计划还没有任务，先运行 PM 分解")
        raw_tasks = [
            {
                "uid": row.task_uid,
                "title": row.title,
                "description": row.description,
                "deps": list(row.deps_json or []),
                "design_section": row.design_section or "",
                "acceptance": list(row.acceptance_json or []),
                "role": row.role_key,
                "effort": row.effort,
                "priority": row.priority,
            }
            for row in rows
        ]
        result = validate_plan(raw_tasks, plan.design_text or "")
        last = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .first()
        )
        version = (last.version + 1) if last else 1
        snapshot_data = result.get("snapshot")
        if snapshot_data:
            s.query(PlanSnapshot).filter(
                PlanSnapshot.plan_id == plan_id, PlanSnapshot.is_valid.is_(True)
            ).update({PlanSnapshot.is_valid: False})
            snapshot = PlanSnapshot(
                plan_id=plan_id,
                version=version,
                tasks_json=result["tasks"],
                dag_json=snapshot_data["dag"],
                waves_json=snapshot_data["waves"],
                critical_path_json=snapshot_data["critical_path"],
                metrics_json=snapshot_data["metrics"],
                coverage_json=snapshot_data.get("coverage") or {},
                validation_json={
                    "ok": True,
                    "errors": [],
                    "warnings": result.get("warnings") or [],
                },
                is_valid=True,
            )
            plan.status = "valid"
            plan.error = None
        else:
            snapshot = PlanSnapshot(
                plan_id=plan_id,
                version=version,
                tasks_json=result.get("tasks") or [],
                dag_json={},
                waves_json={},
                critical_path_json=[],
                metrics_json={},
                coverage_json={},
                validation_json={"ok": False, "errors": result["errors"], "warnings": []},
                is_valid=False,
            )
            plan.status = "invalid"
            plan.error = result["errors"][0]["message"] if result["errors"] else "校验未通过"
        s.add(snapshot)
        plan.updated_at = utcnow()
        snapshot_out = _snapshot_dict(snapshot)
    return {
        "status": "valid" if snapshot_data else "invalid",
        "errors": result["errors"],
        "warnings": result.get("warnings") or [],
        "snapshot": snapshot_out,
        "metrics": snapshot_out["metrics"] if snapshot_out else {},
    }


@router.get("/plans/{plan_id}/tasks/{task_uid}/versions")
def list_task_versions(plan_id: str, task_uid: str) -> dict:
    """任务内容的版本历史（新→旧），用于任务行上的 ``v7`` 展开。"""
    with session_scope() as s:
        task = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid == task_uid)
            .one_or_none()
        )
        if task is None:
            raise _error(404, "task_not_found", "任务不存在")
        rows = task_versions.list_rows(s, plan_id, task_uid)
        return {
            "task_uid": task_uid,
            "current": int(task.version or 1),
            "items": [task_versions.version_dict(row) for row in rows],
        }


@router.get("/plans/{plan_id}/tasks/{task_uid}/versions/{version}")
def get_task_version(plan_id: str, task_uid: str, version: int) -> dict:
    """某个历史版本的完整内容（供查看与对比）。"""
    with session_scope() as s:
        row = task_versions.version_row(s, plan_id, task_uid, version)
        if row is None:
            raise _error(404, "version_not_found", f"任务 {task_uid} 没有 v{version}")
        return task_versions.version_dict(row, include_body=True)


# 结构写入的统一守卫：该计划还有运行中的 run 就把图锁住，paused 放行。
# 只挡结构（节点 / 任务 / 依赖 / 边 / 布局 / 快照恢复 / 编译），
# 只读 GET、校验、评审、门禁裁决都不走这里。
_STRUCTURE_LOCK_RUN_STATUS = "running"


def _ensure_plan_structure_editable(s: Session, plan: Plan) -> None:
    running = (
        s.query(Run)
        .filter(Run.plan_id == plan.id, Run.status == _STRUCTURE_LOCK_RUN_STATUS)
        .first()
    )
    if running is not None:
        raise _error(
            409,
            "plan_running",
            "运行中不能修改编排，请先暂停",
            "到运行页暂停这次运行，改完图再继续；暂停只在节点边界生效。",
            run_id=running.id,
        )


@router.get("/plans/{plan_id}/nodes")
def list_plan_nodes(plan_id: str) -> dict:
    """节点层：每个节点带任务数与最新版本，画布与右栏都用它。"""
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "计划不存在")
        items = plan_nodes.list_with_tasks(s, plan_id)
        return {"plan_id": plan_id, "total": len(items), "items": items}


@router.post("/plans/{plan_id}/nodes", status_code=201)
def create_plan_node(plan_id: str, payload: PlanNodeCreate) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑")
        node = plan_nodes.create_node(
            s,
            plan_id,
            name=payload.name,
            type_key=payload.type_key,
            role_key=payload.role_key,
            x=payload.x,
            y=payload.y,
        )
        s.flush()
        plan.status = "editing"
        return plan_nodes.node_dict(node, [])


@router.patch("/plans/{plan_id}/nodes/{node_uid}")
def patch_plan_node(plan_id: str, node_uid: str, payload: PlanNodePatch) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑")
        node = plan_nodes.get_node(s, plan_id, node_uid)
        if node is None:
            raise _error(404, "node_not_found", "节点不存在")
        node = plan_nodes.update_node(s, node, payload.model_dump(exclude_unset=True))
        s.flush()
        plan.status = "editing"
        tasks = plan_nodes.node_tasks(s, plan_id, node_uid)
        return plan_nodes.node_dict(node, tasks)


@router.delete("/plans/{plan_id}/nodes/{node_uid}", status_code=204)
def delete_plan_node(plan_id: str, node_uid: str) -> Response:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        node = plan_nodes.get_node(s, plan_id, node_uid)
        if node is None:
            raise _error(404, "node_not_found", "节点不存在")
        tasks = plan_nodes.node_tasks(s, plan_id, node_uid)
        if tasks:
            raise _error(
                409,
                "node_not_empty",
                f"节点下还有 {len(tasks)} 个任务",
                "先把任务挪到别的节点，或先删除任务。",
            )
        s.delete(node)
        s.flush()
    return Response(status_code=204)


@router.patch("/plans/{plan_id}/tasks/{task_uid}")
def patch_plan_task(plan_id: str, task_uid: str, payload: PlanTaskPatch) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑")
        task = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid == task_uid)
            .one_or_none()
        )
        if task is None:
            raise _error(404, "task_not_found", "任务不存在")
        data = payload.model_dump(exclude_unset=True)
        if data.get("node_uid"):
            if plan_nodes.get_node(s, plan_id, data["node_uid"]) is None:
                raise _error(
                    400, "node_not_found", "目标节点不存在", "先刷新页面再挪任务。"
                )
        if "deps" in data:
            task.deps_json = data.pop("deps") or []
        if "acceptance" in data:
            task.acceptance_json = data.pop("acceptance") or []
        if "node_key" in data:
            task.node_key = normalize_node_key(data.pop("node_key"), task.role_key)
        for key, value in data.items():
            setattr(task, key, value)
        # 只改角色且没显式给行为节点时，节点跟随角色（保持「节点≈角色」的直觉）
        if "role_key" in data and "node_key" not in payload.model_fields_set:
            task.node_key = normalize_node_key(None, task.role_key)
        # 内容有变才升版并留档：保存一个没改过的表单不会刷出版本
        task_versions.bump(s, task, created_by="user", note=payload.version_note)
        plan.status = "editing"
        plan.updated_at = utcnow()
        s.flush()
        return _task_dict(task)


@router.post("/plans/{plan_id}/tasks", status_code=201)
def add_plan_task(plan_id: str, payload: PlanTaskCreate) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑")
        existing = (
            s.query(PlanTask).filter(PlanTask.plan_id == plan_id).all()
        )
        numbers = []
        for row in existing:
            if row.task_uid.startswith("T") and row.task_uid[1:].isdigit():
                numbers.append(int(row.task_uid[1:]))
        uid = f"T{max(numbers, default=0) + 1}"
        order = max((row.order_index for row in existing), default=-1) + 1
        task = PlanTask(
            plan_id=plan_id,
            task_uid=uid,
            title=payload.title,
            description=payload.description,
            deps_json=payload.deps,
            design_section=payload.design_section,
            acceptance_json=payload.acceptance,
            role_key=payload.role_key,
            node_key=normalize_node_key(payload.node_key, payload.role_key),
            effort=payload.effort.upper(),
            priority=payload.priority.upper(),
            order_index=order,
        )
        s.add(task)
        plan.status = "editing"
        plan.updated_at = utcnow()
        s.flush()
        # 新任务从 v1 开始留档，之后每次内容变更都会升版
        task_versions.record(s, task, created_by="user", note="新建任务")
        return _task_dict(task)


@router.delete("/plans/{plan_id}/tasks/{task_uid}")
def delete_plan_task(plan_id: str, task_uid: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑")
        task = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid == task_uid)
            .one_or_none()
        )
        if task is None:
            raise _error(404, "task_not_found", "任务不存在")
        s.delete(task)
        # 版本行没有数据库级级联（SQLite 默认不强制外键），显式清掉
        s.query(PlanTaskVersion).filter(
            PlanTaskVersion.plan_id == plan_id,
            PlanTaskVersion.task_uid == task_uid,
        ).delete(synchronize_session=False)
        affected: list[str] = []
        others = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid != task_uid)
            .all()
        )
        for other in others:
            deps = list(other.deps_json or [])
            if task_uid in deps:
                deps = [dep for dep in deps if dep != task_uid]
                other.deps_json = deps
                affected.append(other.task_uid)
        plan.status = "editing"
        plan.updated_at = utcnow()
    return {"deleted": task_uid, "removed_from": affected}


@router.patch("/plans/{plan_id}/layout")
def save_plan_layout(plan_id: str, payload: PlanLayout) -> dict:
    """持久化画布坐标（拖拽节点后回写）。"""
    cleaned: dict[str, dict[str, float]] = {}
    for uid, pos in payload.positions.items():
        if not isinstance(pos, dict):
            continue
        try:
            x = float(pos.get("x", 0))
            y = float(pos.get("y", 0))
        except (TypeError, ValueError):
            continue
        cleaned[str(uid)] = {"x": round(x, 1), "y": round(y, 1)}
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status == "archived":
            raise _error(400, "plan_locked", "已归档的计划不能调整画布")
        plan.layout_json = cleaned
        plan.updated_at = utcnow()
    return {"plan_id": plan_id, "positions": cleaned}


@router.post("/plans/{plan_id}/deps", status_code=201)
def add_plan_dep(plan_id: str, payload: PlanDep) -> dict:
    """新增一条依赖：source 是 target 的前置任务。"""
    source = payload.source.strip().upper()
    target = payload.target.strip().upper()
    if source == target:
        raise _error(400, "self_dependency", "任务不能依赖自己")
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑依赖")
        tasks = s.query(PlanTask).filter(PlanTask.plan_id == plan_id).all()
        by_uid = {task.task_uid: task for task in tasks}
        if source not in by_uid or target not in by_uid:
            raise _error(404, "task_not_found", "依赖两端的任务必须都存在")
        deps_map = {uid: list(task.deps_json or []) for uid, task in by_uid.items()}
        if source in deps_map[target]:
            raise _error(409, "dependency_exists", f"{target} 已经依赖 {source}")
        deps_map[target] = [*deps_map[target], source]
        cycle = find_cycle(deps_map)
        if cycle:
            raise _error(
                400,
                "dependency_cycle",
                "新增依赖会形成环",
                " → ".join(cycle),
                cycle=cycle,
            )
        by_uid[target].deps_json = deps_map[target]
        plan.status = "editing"
        plan.updated_at = utcnow()
        s.flush()
        return {"task": _task_dict(by_uid[target]), "source": source, "target": target}


@router.delete("/plans/{plan_id}/deps")
def delete_plan_dep(plan_id: str, source: str, target: str) -> dict:
    """删除一条依赖：从 target 的 deps 中移除 source。"""
    source = source.strip().upper()
    target = target.strip().upper()
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能编辑依赖")
        task = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid == target)
            .one_or_none()
        )
        if task is None:
            raise _error(404, "task_not_found", "任务不存在")
        deps = list(task.deps_json or [])
        if source not in deps:
            raise _error(404, "dependency_missing", f"{target} 并不依赖 {source}")
        task.deps_json = [dep for dep in deps if dep != source]
        plan.status = "editing"
        plan.updated_at = utcnow()
        s.flush()
        return {"task": _task_dict(task), "source": source, "target": target}


@router.get("/plans/{plan_id}/snapshots")
def list_snapshots(plan_id: str) -> dict:
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "计划不存在")
        rows = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .all()
        )
        return {
            "items": [
                {
                    "version": row.version,
                    "metrics": row.metrics_json or {},
                    "is_valid": row.is_valid,
                    "validation": row.validation_json or {},
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ]
        }


@router.get("/plans/{plan_id}/snapshots/{version}")
def get_snapshot(plan_id: str, version: int) -> dict:
    """只读回看某一版快照：给前端「切到 v3 看一眼」用，不写任何规划数据。

    与 restore 的区别是这里只读：restore 会删掉当前 plan_tasks 并按快照重建。
    """
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "计划不存在")
        row = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id, PlanSnapshot.version == version)
            .one_or_none()
        )
        if row is None:
            raise _error(404, "snapshot_not_found", "快照不存在")
        data = _snapshot_dict(row, include_tasks=True) or {}
        # 快照里存的是生成当时的原样字段；node_key 是后来才有的，缺失时按角色兜底，
        # 保证前端拿到的一律是完整形状（与 /plans/{id} 的 tasks 同构）。
        data["tasks"] = [
            {
                "task_uid": item.get("task_uid") or item.get("uid"),
                "title": item.get("title") or "",
                "description": item.get("description") or "",
                "deps": item.get("deps") or [],
                "design_section": item.get("design_section"),
                "acceptance": item.get("acceptance") or [],
                "role_key": item.get("role_key") or item.get("role") or "dev",
                "node_key": item.get("node_key") or item.get("role_key") or item.get("role") or "dev",
                "effort": item.get("effort") or "M",
                "priority": item.get("priority") or "P1",
            }
            for item in (row.tasks_json or [])
        ]
        return data


@router.post("/plans/{plan_id}/restore/{version}")
def restore_snapshot(plan_id: str, version: int) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能恢复快照")
        snapshot = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id, PlanSnapshot.version == version)
            .one_or_none()
        )
        if snapshot is None:
            raise _error(404, "snapshot_not_found", "快照不存在")
        s.query(PlanTask).filter(PlanTask.plan_id == plan_id).delete()
        for index, task in enumerate(snapshot.tasks_json or []):
            s.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=task.get("task_uid"),
                    title=task.get("title") or "",
                    description=task.get("description") or "",
                    deps_json=task.get("deps") or [],
                    design_section=task.get("design_section"),
                    acceptance_json=task.get("acceptance") or [],
                    role_key=task.get("role_key") or "dev",
                    effort=task.get("effort") or "M",
                    priority=task.get("priority") or "P1",
                    order_index=index,
                )
            )
        plan.status = "editing"
        plan.updated_at = utcnow()
    return _load_plan(plan_id)


@router.post("/plans/{plan_id}/archive")
def archive_plan(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status == "generating":
            raise _error(400, "generating", "生成中的计划不能归档，先取消")
        plan.status = "archived"
        plan.updated_at = utcnow()
    return _load_plan(plan_id)


@router.post("/plans/{plan_id}/commit")
async def commit_plan(plan_id: str, payload: PlanCommit) -> dict:
    if payload.mode not in {"save", "run"}:
        raise _error(400, "mode", "提交模式必须是 save 或 run")
    if payload.budget_tokens is not None and not (10_000 <= payload.budget_tokens <= 20_000_000):
        raise _error(
            400,
            "budget",
            "预算需在 10,000 到 20,000,000 tokens 之间",
            "留空则使用系统默认预算。",
        )
    budget_tokens = int(payload.budget_tokens or settings.default_budget_tokens)
    run_id: str | None = None
    created_run = False
    design_text = ""
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status != "committed":
            if plan.status != "valid":
                raise _error(
                    400,
                    "plan_not_valid",
                    "只有校验通过的计划才能提交",
                    "先修复校验错误并重新校验。",
                )
            if payload.mode == "save":
                plan.status = "committed"
                plan.updated_at = utcnow()
            else:
                workflow = (
                    s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
                )
                if workflow is None:
                    raise _error(400, "workflow_missing", "默认工作流尚未初始化")
                run_id = new_run_id()
                design_text = plan.design_text or ""
                rows = (
                    s.query(PlanTask)
                    .filter(PlanTask.plan_id == plan_id)
                    .order_by(PlanTask.order_index.asc())
                    .all()
                )
                deps_map = {row.task_uid: list(row.deps_json or []) for row in rows}
                waves = compute_waves(deps_map)
                sections = list(plan.sections_json or [])
                phase_of: dict[str, int | None] = {}
                for row in rows:
                    phase_of[row.task_uid] = _section_index(
                        sections, match_section(row.design_section, sections)
                    )
                phase_order = {
                    position: index
                    for index, position in enumerate(
                        sorted({value for value in phase_of.values() if value is not None}), start=1
                    )
                }
                phase_labels = {
                    position: sections[position]["title"] for position in phase_order
                }

                def phase_label(uid: str) -> str:
                    position = phase_of.get(uid)
                    return phase_labels.get(position, "未归类") if position is not None else "未归类"

                node_keys = {
                    row.task_uid: normalize_node_key(row.node_key, row.role_key)
                    for row in rows
                }

                def node_key_of(uid: str) -> str:
                    return node_keys.get(uid, "dev")

                # 冻结版本：运行必须绑定一份不可变定义，历史 run 才不会被后续编辑带跑。
                # 快照来自 /validate（is_valid=True），这里只补指纹与发布时刻，不改内容。
                published = (
                    s.query(PlanSnapshot)
                    .filter(
                        PlanSnapshot.plan_id == plan_id,
                        PlanSnapshot.is_valid.is_(True),
                    )
                    .order_by(PlanSnapshot.version.desc())
                    .first()
                )
                if published is None:
                    raise _error(
                        400,
                        "snapshot_missing",
                        "缺少有效快照，无法冻结版本",
                        "先执行一次校验生成快照再提交。",
                    )
                digest = published.definition_hash or definition_hash(
                    published.tasks_json or [], published.dag_json or {}
                )
                if published.definition_hash != digest:
                    published.definition_hash = digest
                published.published_at = utcnow()

                run = Run(
                    id=run_id,
                    workflow_id=workflow.id,
                    status="created",
                    current_phase="execution",
                    idea_text=f"编排工作台 {plan_id}：{plan.product_name}（{len(rows)} 个任务 / {len(phase_order)} 个阶段）",
                    budget_tokens=budget_tokens,
                    plan_id=plan_id,
                    plan_version=published.version,
                    definition_hash=digest,
                )
                s.add(run)
                s.flush()
                for row in rows:
                    s.add(
                        Task(
                            run_id=run_id,
                            task_uid=row.task_uid,
                            title=row.title,
                            deps_json=list(row.deps_json or []),
                            design_section=row.design_section,
                            test_cases_json=list(row.acceptance_json or []),
                            assignee_json={
                                "role_key": row.role_key,
                                "phase": phase_label(row.task_uid),
                            },
                            node_key=node_key_of(row.task_uid),
                            wave=waves.get(row.task_uid, 1),
                            status="pending",
                        )
                    )
                dev_keys: list[str] = []
                for index, row in enumerate(rows):
                    key = f"dev_{row.task_uid}"
                    dev_keys.append(key)
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key=key,
                            type="AGENT",
                            name=f"开发 {row.task_uid} {row.title}",
                            phase="execution",
                            status="pending",
                            assignee_json={"role_key": row.role_key},
                            deps_json=[f"dev_{dep}" for dep in (row.deps_json or [])],
                            config_json={
                                "task_uid": row.task_uid,
                                "task_title": row.title,
                                "design_section": row.design_section,
                                "behaviour": node_key_of(row.task_uid),
      "type_key": "agent.task",
                                # 计划节点的 uid：运行期按 node_uid 精确匹配团队分配，
                                # 而不是按角色/家族模糊蹭到别人的模型与资源。
                                "node_uid": row.node_uid,
                                "phase": phase_label(row.task_uid),
                                "phase_index": (
                                    phase_order[phase_of[row.task_uid]]
                                    if phase_of.get(row.task_uid) is not None
                                    else 0
                                ),
                                "role_key": row.role_key,
                                "description": row.description,
                                "effort": row.effort,
                                "priority": row.priority,
                            },
                            max_attempts=3,
                            order_index=index,
                            wave=waves.get(row.task_uid, 1),
                        )
                    )
                base_wave = max(waves.values(), default=1)
                accept_deps: list[str] = list(dev_keys)
                if dev_keys:
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="verify",
                            type="VERIFY",
                            name="验证测试",
                            phase="execution",
                            status="pending",
                            deps_json=dev_keys,
                            config_json={
                                "type_key": "verify.command",
      "command": 'python -m unittest discover -s . -p "test_*.py"'
                            },
                            max_attempts=2,
                            order_index=len(rows),
                            wave=base_wave + 1,
                        )
                    )
                    accept_deps = ["verify"]

                # 评审节点：读 workspace + 验收标准，产出 review 工件；阻塞项由编排器回退任务。
                review_key: str | None = None
                if dev_keys and payload.review:
                    review_key = "review"
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="review",
                            type="REVIEW",
                            name="代码评审",
                            phase="execution",
                            status="pending",
                            deps_json=["verify"],
                            config_json={
                                "type_key": "agent.review",
      "task_uids": [row.task_uid for row in rows],
                                "max_rounds": 2,
                                "round": 1,
                                "artifact": "review",
                                "kind": "plan_review",
                                "timeout_s": 600,
                            },
                            max_attempts=2,
                            order_index=len(rows) + 1,
                            wave=base_wave + 2,
                        )
                    )
                    accept_deps = ["review"]

                # 验收门：计划 Run 不再「verify 通过即结束」，保留最后一次人工确认。
                if dev_keys and payload.accept_gate:
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="gate_accept",
                            type="HUMAN_GATE",
                            name="验收确认",
                            phase="execution",
                            status="pending",
                            deps_json=accept_deps,
                            config_json={
                                "type_key": "gate.human",
      "title": "验收确认",
                                "description": "确认评审报告、验证结果与交付物后再结束运行。",
                                "artifact": review_key or "design",
                                "kind": "accept",
                            },
                            max_attempts=1,
                            order_index=len(rows) + 2,
                            wave=base_wave + 3,
                        )
                    )
                # 运行启动即固化团队配置：模型与资源写进节点快照，
                # 之后改计划配置不会回溯影响这次运行（Run 只读，见团队配置面板）。
                s.flush()
                plan_team = team_engine.team_for_plan(s, plan_id)
                if plan_team is not None:
                    team_engine.apply(s, plan_team, plan_id=plan_id, run_id=run_id)
                plan.status = "committed"
                plan.run_id = run_id
                plan.updated_at = utcnow()
                created_run = True
        run_id = plan.run_id or run_id
    if created_run and run_id:
        write_artifact(
            run_id,
            "design",
            design_text,
            created_by="plan",
            inputs=["plan"],
            status="approved",
        )
        orchestrator.start(run_id)
    result = _load_plan(plan_id)
    return {**result, "run_id": run_id}


# 运行一旦进入这三个状态就不再推进，计划才可以被删除。
# 其余状态（created/running/waiting_human）说明还有编排器在跑，删计划会让它写空指针。
_RUN_TERMINAL = {"finished", "failed", "stopped"}


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: str) -> dict:
    """删掉一张计划，连同它下面全部节点、任务、任务版本与快照。

    三条守卫，都是「删了会留下半截状态」的情况：

    1. 生成/校验中的计划——后台任务还在写它，先取消；
    2. 已产出运行且运行未结束——编排器还在推进，先停运行；
    3. 运行已结束的计划——允许删除，但把运行的 `plan_id` 摘掉而不是级联删运行。
       运行记录是执行历史，比计划更值得留；它不该因为计划被清理而消失。

    运行记录本身不删，只断开引用：`detached_runs` 里会列出被断开的 run id。
    """
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status in {"generating", "validating"}:
            raise _error(
                400,
                "plan_busy",
                "生成或校验中的计划不能删除",
                "先点取消，等状态回到可编辑再删。",
            )

        linked = {run.id: run for run in s.query(Run).filter(Run.plan_id == plan_id).all()}
        if plan.run_id and plan.run_id not in linked:
            run = s.get(Run, plan.run_id)
            if run is not None:
                linked[run.id] = run
        active = [run for run in linked.values() if run.status not in _RUN_TERMINAL]
        if active:
            raise _error(
                409,
                "plan_running",
                f"计划已启动运行 {active[0].id}，运行没结束不能删计划",
                "到运行记录里停止这次运行，或在运行页确认它已结束后再删。",
                run_ids=[run.id for run in active],
            )

        deleted = {
            "task_versions": s.query(PlanTaskVersion)
            .filter(PlanTaskVersion.plan_id == plan_id)
            .delete(synchronize_session=False),
            "tasks": s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id)
            .delete(synchronize_session=False),
            "nodes": s.query(PlanNode)
            .filter(PlanNode.plan_id == plan_id)
            .delete(synchronize_session=False),
            "snapshots": s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .delete(synchronize_session=False),
        }
        detached = sorted(linked)
        for run in linked.values():
            run.plan_id = None
            run.plan_version = None
        s.delete(plan)

    return {"id": plan_id, "deleted": deleted, "detached_runs": detached}


# ------------------------------------------------------------------ 编排图
# 节点层之上的「边」：把串行任务列表编译成可并行、可回退的流程图。
# 编译只认 draft/generated/valid/invalid/editing/failed，运行中或已提交的图必须冻结。

# 只有归档计划不允许再动图：提交过（committed）的计划在暂停/未运行时要能继续改，
# 运行中由 _ensure_plan_structure_editable 先挡住（409 plan_running），不靠状态冻结。
_GRAPH_LOCKED = {"committed", "archived"}
_GRAPH_BUSY = {"generating", "validating"}


class PlanEdgeCreate(BaseModel):
    from_node: str
    to_node: str
    kind: str = "flow"
    label: str = ""
    condition: str = ""


class PlanCompileBody(BaseModel):
    force: bool = False
    layout: bool = True


def _edge_dict(edge: PlanEdge) -> dict:
    return {
        "from_node": edge.from_node,
        "to_node": edge.to_node,
        "kind": edge.kind,
        "label": edge.label or "",
        "condition": edge.condition or "",
        "order_index": edge.order_index,
    }


def _ensure_graph_editable(s: Session, plan: Plan) -> None:
    """手工改边沿用节点/依赖接口的规则：运行中先锁图，已提交、已归档就锁，状态码 400。"""
    _ensure_plan_structure_editable(s, plan)
    if plan.status in _GRAPH_LOCKED:
        raise _error(
            400,
            "plan_locked",
            "Committed or archived plans cannot be edited",
            "Restore the plan to an editable state before changing its graph.",
        )


def _ensure_compilable(s: Session, plan: Plan) -> None:
    """编译额外挡住运行中的状态，避免和生成线程抢同一张图。"""
    _ensure_plan_structure_editable(s, plan)
    if plan.status in _GRAPH_LOCKED:
        raise _error(
            409,
            "plan_locked",
            "Committed or archived plans cannot be compiled",
            "Restore the plan to an editable state before compiling its graph.",
        )
    if plan.status in _GRAPH_BUSY:
        raise _error(
            409,
            "plan_busy",
            "The plan is being generated or validated",
            "Wait for the current generation to finish, then compile again.",
        )


def _graph_error(exc: ValueError) -> HTTPException:
    return _error(
        400,
        "graph_invalid",
        str(exc),
        "Fix the offending edge and try again.",
    )


@router.get("/plans/{plan_id}/edges")
def list_plan_edges(plan_id: str) -> dict:
    """按 order_index 返回整张图；画布用它画连线。"""
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "Plan not found")
        rows = (
            s.query(PlanEdge)
            .filter(PlanEdge.plan_id == plan_id)
            .order_by(PlanEdge.order_index, PlanEdge.id)
            .all()
        )
        items = [_edge_dict(edge) for edge in rows]
        return {"plan_id": plan_id, "total": len(items), "items": items}


@router.post("/plans/{plan_id}/edges", status_code=201)
def create_plan_edge(plan_id: str, payload: PlanEdgeCreate) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "Plan not found")
        _ensure_graph_editable(s, plan)
        kind = (payload.kind or "flow").strip()
        if kind not in plan_compile.EDGE_KINDS:
            raise _error(
                400,
                "invalid_edge_kind",
                f"Unsupported edge kind: {kind}",
                "Use one of: " + ", ".join(plan_compile.EDGE_KINDS) + ".",
            )
        try:
            plan_compile.validate_edge(
                s,
                plan_id,
                from_node=payload.from_node,
                to_node=payload.to_node,
                kind=kind,
            )
        except plan_compile.GraphEdgeError as exc:
            raise _error(
                400, exc.code, str(exc), "Check the node ids and the edge kind."
            ) from exc

        existing = (
            s.query(PlanEdge)
            .filter(
                PlanEdge.plan_id == plan_id,
                PlanEdge.from_node == payload.from_node,
                PlanEdge.to_node == payload.to_node,
                PlanEdge.kind == kind,
            )
            .first()
        )
        if existing is not None:
            raise _error(
                409,
                "edge_exists",
                "This edge already exists",
                "Patch the existing edge instead of adding a duplicate.",
            )
        order_index = (
            s.query(func.max(PlanEdge.order_index))
            .filter(PlanEdge.plan_id == plan_id)
            .scalar()
        )
        edge = PlanEdge(
            plan_id=plan_id,
            from_node=payload.from_node,
            to_node=payload.to_node,
            kind=kind,
            label=(payload.label or "").strip(),
            condition=(payload.condition or "").strip(),
            order_index=(order_index or 0) + 1,
        )
        s.add(edge)
        s.flush()
        plan.status = "editing"
        return _edge_dict(edge)


@router.delete("/plans/{plan_id}/edges")
def delete_plan_edge(
    plan_id: str,
    from_: str = Query(..., alias="from"),
    to: str = Query(..., alias="to"),
    kind: str | None = Query(None),
) -> dict:
    """删边：kind 不传就删这两点之间的所有边；删不到的返回 0，方便前端重试。"""
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "Plan not found")
        _ensure_graph_editable(s, plan)
        query = s.query(PlanEdge).filter(
            PlanEdge.plan_id == plan_id,
            PlanEdge.from_node == from_,
            PlanEdge.to_node == to,
        )
        if kind:
            query = query.filter(PlanEdge.kind == kind)
        removed = query.delete(synchronize_session=False)
        s.flush()
        plan.status = "editing"
        return {"removed": removed}


@router.post("/plans/{plan_id}/compile")
def compile_plan_graph(plan_id: str, payload: PlanCompileBody | None = None) -> dict:
    """把设计章节编译成并行图：扇出 → 汇合 → 判定 → 人审 → 结束。"""
    body = payload or PlanCompileBody()
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "Plan not found")
        _ensure_compilable(s, plan)
        try:
            return plan_compile.compile_plan(
                s, plan, force=body.force, layout=body.layout
            )
        except ValueError as exc:
            raise _graph_error(exc) from exc
