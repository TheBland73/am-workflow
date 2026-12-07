"""结构编辑：节点、任务、布局、依赖边。"""

from __future__ import annotations

from fastapi import Response
from sqlalchemy.orm import Session

from app.api.schemas import (
    PlanDep,
    PlanLayout,
    PlanNodeCreate,
    PlanNodePatch,
    PlanTaskCreate,
    PlanTaskPatch,
)
from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanTask,
    PlanTaskVersion,
    Run,
    utcnow,
)
from app.engine import plan_nodes, task_versions
from app.engine.planner import (
    find_cycle,
    normalize_node_key,
)
from app.graph import document as graph_doc

from .common import (
    _error,
    _task_dict,
    router,
)

#: 这些状态的运行还在「用」这张计划：计划编辑不再影响它们（拓扑已定格），
#: 但继续改图会让人误以为旧运行跟着变，所以一律要求 fork。
_STRUCTURE_LOCK_RUN_STATUSES = ("running", "paused", "waiting_human")


def _ensure_plan_structure_editable(s: Session, plan: Plan) -> None:
    active = (
        s.query(Run)
        .filter(Run.plan_id == plan.id, Run.status.in_(_STRUCTURE_LOCK_RUN_STATUSES))
        .order_by(Run.created_at.desc())
        .first()
    )
    if active is not None:
        raise _error(
            409,
            "fork_required",
            "这条计划有未结束的运行，改图必须 fork",
            "运行建起时拓扑已定格到 graph.snapshot.json，改计划不会改变在跑的那一条；"
            "要换图请到运行页 fork 一条新运行。",
            run_id=active.id,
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
        node = plan_nodes.update_node(
            s, plan, node_uid, payload.model_dump(exclude_unset=True)
        )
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
        if data.get("node_uid") and plan_nodes.get_node(s, plan_id, data["node_uid"]) is None:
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
        # 节点坐标是图的一部分（写在真相里，并记进 dragged：重排时用户的位置永远保留）；
        # 任务坐标不在图里，继续留在 plans.layout_json。
        node_uids = {node["uid"] for node in graph_doc.load_document(s, plan)["nodes"]}
        node_points = {uid: pos for uid, pos in cleaned.items() if uid in node_uids}
        if node_points:

            def change(document: dict) -> None:
                for uid, pos in node_points.items():
                    document["layout"][uid] = [float(pos["x"]), float(pos["y"])]
                dragged = {
                    str(uid) for uid in (document["options"].get("dragged") or [])
                }
                document["options"]["dragged"] = sorted(dragged | set(node_points))

            graph_doc.mutate_document(s, plan, change)
        plan.layout_json = {
            uid: pos for uid, pos in cleaned.items() if uid not in node_uids
        }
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
