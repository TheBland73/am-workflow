"""计划本体的建立、读取、归档与删除。"""

from __future__ import annotations

from sqlalchemy import func

from app.api.schemas import (
    PlanCreate,
)
from app.artifacts.store import latest_artifact, parse_front_matter, read_artifact
from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanNode,
    PlanSnapshot,
    PlanTask,
    PlanTaskVersion,
    Run,
    new_run_id,
    utcnow,
)
from app.engine.planner import (
    extract_sections,
)

from .plan_lookup import _load_plan
from .plan_payload import (
    _error,
    _plan_dict,
    router,
)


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
        raise _error(
            400,
            "design_too_short",
            "设计规格至少需要 200 字",
            "粘贴完整设计文档，或从已完成的运行导入 design 工件。",
        )
    plan_id = new_run_id()
    sections = extract_sections(design_text)
    if not sections:
        raise _error(
            400,
            "no_sections",
            "设计规格中没有识别到 Markdown 章节",
            "用 `## 1 模块划分` 这样的编号标题组织设计。",
        )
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


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str) -> dict:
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
