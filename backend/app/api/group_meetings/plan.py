"""计划面：从组会生成/重编译计划。"""

from __future__ import annotations

from fastapi import HTTPException

from app.artifacts.store import latest_artifact, parse_front_matter, read_record
from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanTask,
    Run,
    Task,
    new_run_id,
)
from app.engine import plan_compile, task_versions
from app.engine.doc_read import role_of
from app.engine.doc_read import task_rows as doc_task_rows
from app.engine.planner import extract_sections

from .common import (
    router,
)


def _run_task_rows(s, run_id: str) -> list[dict]:
    """把任务行拍成纯 dict（出 session 块再用），**文档优先**。

    值以 ``task.md`` 为准：组会之后人可能在文档里改了验收标准或依赖，直接读库行会把
    旧值编译进新计划。库行只补执行态（``node_key``）与文档还没收编的行。
    """
    rows = (s.query(Task).filter(Task.run_id == run_id)
            .order_by(Task.wave.asc(), Task.id.asc()).all())
    return [
        {
            "task_uid": str(row["task_uid"]),
            "title": str(row["title"]),
            "deps": [str(item) for item in (row["deps"] or [])],
            "design_section": row["design_section"] or "",
            "acceptance": list(row["test_cases"] or []),
            "role_key": role_of(row["assignee"]),
            "node_key": str(row["node_key"] or "dev"),
        }
        for row in doc_task_rows(run_id, rows)
    ]


def _compile_plan_now(plan_id: str) -> dict:
    """编译计划图：失败只回报错误，不让交接整体 500。"""
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            return {"compiled": False, "error": "计划不存在"}
        try:
            stats = plan_compile.compile_plan(s, plan, force=True, layout=True)
        except Exception as exc:
            return {"compiled": False, "error": str(exc)}
        plan.status = "valid"
        plan.error = None
        s.flush()
    return {"compiled": True, "nodes": int(stats.get("nodes") or 0),
            "edges": int(stats.get("edges") or 0),
            "kinds": stats.get("kinds") or {}}


@router.post("/group-meetings/{run_id}/plan", status_code=201)
def group_meeting_plan(run_id: str) -> dict:
    """把组会跑出来的任务图交接成一条 plan（可编译、可提交执行）。

    幂等：同一条 run 已有 plan 时直接复用并重新编译，不重复建。
    前置条件：design 工件（≥200 字、含编号章节）与 taskgraph 落下的任务行都存在。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "组会不存在")
        idea = (run.idea_text or "").strip()
        existing = (s.query(Plan).filter(Plan.run_id == run_id)
                    .order_by(Plan.id.desc()).first())
        existing_id = existing.id if existing is not None else None
        tasks = _run_task_rows(s, run_id)
    if existing_id is not None:
        with session_scope() as s:          # 老 run 可能是加这个字段之前交接的，补上挂链
            run_row = s.get(Run, run_id)
            if run_row is not None and run_row.plan_id != existing_id:
                run_row.plan_id = existing_id
        return {"plan_id": existing_id, "created": False, "task_count": len(tasks),
                **_compile_plan_now(existing_id)}
    if not tasks:
        raise HTTPException(400, "组会还没有任务图：等 taskgraph 节点完成后再交接")
    record = latest_artifact(run_id, "design")
    if record is None:
        raise HTTPException(400, "组会还没有设计规格：等 design 节点完成后再交接")
    _meta, design_text = parse_front_matter(read_record(record) or "")
    design_text = design_text.strip()
    if len(design_text) < 200:
        raise HTTPException(400, "设计规格过短（少于 200 字），无法作为计划依据")
    sections = extract_sections(design_text)
    if not sections:
        raise HTTPException(400, "设计规格里没有识别到编号章节（`## 1 模块划分`），无法切分任务")
    product_name = (idea.splitlines()[0] if idea else "组会交接计划").strip()[:120]
    plan_id = new_run_id()
    with session_scope() as s:
        s.add(Plan(id=plan_id, product_name=product_name, source_type="artifact",
                   source_ref=f"{run_id}:design", design_text=design_text,
                   sections_json=sections, status="draft", run_id=run_id))
        s.flush()
        # 反向挂回 run：组会页据此显示「已交接」并直接给编排图入口
        run_row = s.get(Run, run_id)
        if run_row is not None:
            run_row.plan_id = plan_id
        for index, item in enumerate(tasks):
            task = PlanTask(plan_id=plan_id, task_uid=item["task_uid"],
                            title=item["title"], description="",
                            deps_json=item["deps"],
                            design_section=item["design_section"],
                            acceptance_json=item["acceptance"],
                            role_key=item["role_key"], node_key=item["node_key"],
                            effort="M", priority="P1", order_index=index)
            s.add(task)
            s.flush()
            task_versions.record(s, task, created_by="group_meeting",
                                 note="组会任务图交接")
        s.flush()
    return {"plan_id": plan_id, "created": True, "task_count": len(tasks),
            **_compile_plan_now(plan_id)}
