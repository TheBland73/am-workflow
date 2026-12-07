"""把一次运行的「任务分解」交给编排器：运行 → 计划。

链路「任务分解（task.md）→ 任务编排（画布 + 编排器）→ 执行」中间原来有一道口子
（`backend/app/api/group_meetings/plan.py`），P2-2 把组会产品面降级成节点行为时一起删了，
于是任务分解完就断在这里。这里补回唯一一条正式通道：

- 读 `tasks` 行（`task_uid / title / deps_json / assignee_json`），生成规范化图
  （`app/graph/document.py` 的真相：节点 + 边）；
- 计划落库并跑一次校验，产出 `PlanSnapshot`，`status=valid` 之后就能
  `POST /plans/{id}/commit` 变成一条新运行（提交逻辑在 `app/engine/plan_commit.py`）。

为什么不做「运行中就地长出新节点」：`docs/adr/0011` 定死了运行建起来就定格
（`graph.snapshot.json` 只写一次），运行期拓扑不是可写对象。要换图只能 fork / 新提交，
所以任务分解的产物必须走计划这条正规通道。
"""

from __future__ import annotations

import re

from fastapi import HTTPException

from app.artifacts.store import read_artifact
from app.db.base import session_scope
from app.db.models import Plan, PlanTask, Run, Task
from app.engine.planner import ROLE_KEYS, extract_sections, match_section
from app.graph import document as graph_document

from .common import router

TASK_TYPE_KEY = "agent.task"
PRODUCT_NAME_MAX = 60
TITLE_MIN, TITLE_MAX = 6, 40
DESC_MIN, DESC_MAX = 20, 200
ACCEPTANCE_MAX = 5
UID_RE = re.compile(r"^T\d+$")
DEFAULT_ACCEPTANCE = "自动测试通过"


def _title(task: Task, index: int) -> str:
    text = (task.title or "").strip() or f"任务 {index + 1}"
    if len(text) < TITLE_MIN:
        text = f"{text} 实现"
    return text[:TITLE_MAX]


def _acceptance(task: Task) -> list[str]:
    entries = [
        str(item).strip() for item in (task.test_cases_json or []) if str(item).strip()
    ]
    entries = [item for item in entries if len(item) >= 4][:ACCEPTANCE_MAX]
    return entries or [DEFAULT_ACCEPTANCE]


def _design_section(task: Task, sections: list[dict]) -> str:
    """任务行里的章节是「4」「3」这类索引，校验只认设计规格里真实出现的标题。"""
    matched = match_section(task.design_section, sections)
    if matched is None:
        matched = match_section(task.title, sections)
    if matched is None:
        return sections[0]["title"] if sections else ""
    return str(matched["title"])


def _description(title: str, section: str, acceptance: list[str]) -> str:
    pieces = [title]
    if section:
        pieces.append(f"章节：{section}")
    pieces.append("验收：" + "；".join(acceptance))
    text = "。".join(piece for piece in pieces if piece)
    if len(text) < DESC_MIN:
        text = f"{text}。按设计规格实现并通过自动验证"
    return text[:DESC_MAX]


def _rows(tasks: list[Task], sections: list[dict]) -> list[dict]:
    """任务行 → 计划任务（校验口径要的字段一次补齐，不留给前端补）。"""
    uids = {
        task.task_uid: (
            task.task_uid
            if UID_RE.match(task.task_uid or "")
            else f"T{index + 1}"
        )
        for index, task in enumerate(tasks)
    }
    rows: list[dict] = []
    for index, task in enumerate(tasks):
        title = _title(task, index)
        acceptance = _acceptance(task)
        section = _design_section(task, sections)
        assignee = task.assignee_json or {}
        role_key = str(assignee.get("role_key") or "").strip()
        rows.append(
            {
                "uid": uids[task.task_uid],
                "title": title,
                "description": _description(title, section, acceptance),
                "deps": [
                    uids[dep]
                    for dep in (task.deps_json or [])
                    if dep in uids and dep != task.task_uid
                ],
                "design_section": section,
                "acceptance": acceptance,
                "role_key": role_key if role_key in ROLE_KEYS else "dev",
                "node_key": task.node_key or "dev",
                "order_index": index,
            }
        )
    return rows


def _document(rows: list[dict]) -> dict:
    """计划任务 → 规范化图。一条任务一个节点，`deps` 一条边。"""
    nodes: list[dict] = []
    edges: list[dict] = []
    for row in rows:
        nodes.append(
            {
                "uid": row["uid"],
                "name": row["title"],
                "type_key": TASK_TYPE_KEY,
                "role_key": row["role_key"],
                "description": row["description"],
                "order_index": row["order_index"],
            }
        )
        for dep in row["deps"]:
            edges.append(
                {
                    "from": dep,
                    "to": row["uid"],
                    "kind": "flow",
                    "label": "",
                    "condition": "",
                    "order_index": row["order_index"],
                }
            )
    return {
        "template_key": "sdlc_v1",
        "options": {},
        "nodes": nodes,
        "edges": edges,
        "layout": {},
    }


def _product_name(run: Run) -> str:
    idea = (run.idea_text or "").strip().splitlines()
    first = idea[0].strip() if idea else ""
    return (first[:PRODUCT_NAME_MAX] or f"运行 {run.id} 的任务分解")


def _existing_plan(run_id: str) -> Plan | None:
    with session_scope() as s:
        return (
            s.query(Plan)
            .filter(Plan.source_type == "run", Plan.source_ref == run_id)
            .order_by(Plan.created_at.asc())
            .first()
        )


@router.post("/runs/{run_id}/plan", status_code=201)
def plan_from_run(run_id: str) -> dict:
    """把这次运行的任务分解交给编排器；重复调用返回同一份计划（幂等）。"""
    existing = _existing_plan(run_id)
    if existing is not None:
        return _load(existing.id)

    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(
                404,
                detail={
                    "code": "run_not_found",
                    "message": "运行不存在",
                    "hint": "",
                    "details": {"run_id": run_id},
                },
            )
        tasks = (
            s.query(Task)
            .filter(Task.run_id == run_id)
            .order_by(Task.id.asc())
            .all()
        )
        if not tasks:
            raise HTTPException(
                409,
                detail={
                    "code": "no_tasks",
                    "message": "这次运行还没有任务分解",
                    "hint": "先让运行走到任务分解（tasks / taskgraph）之后再来编排。",
                    "details": {"run_id": run_id},
                },
            )
        design_text = (read_artifact(run_id, "design") or "").strip()
        if not design_text:
            design_text = (run.idea_text or "").strip()
        sections = extract_sections(design_text)
        rows = _rows(tasks, sections)
        plan = Plan(
            product_name=_product_name(run),
            source_type="run",
            source_ref=run_id,
            design_text=design_text,
            sections_json=sections,
            status="draft",
        )
        s.add(plan)
        s.flush()
        graph_document.save_document(s, plan, _document(rows))
        # 图是真相，任务是图上的节点内容：`plan_tasks` 是投影，commit/validate 都读它。
        for row in rows:
            s.add(
                PlanTask(
                    plan_id=plan.id,
                    task_uid=row["uid"],
                    title=row["title"],
                    description=row["description"],
                    deps_json=row["deps"],
                    design_section=row["design_section"],
                    acceptance_json=row["acceptance"],
                    role_key=row["role_key"],
                    node_key=row["node_key"],
                    node_uid=row["uid"],
                    order_index=row["order_index"],
                )
            )
        plan_id = plan.id

    # 校验走与 `POST /plans/{id}/validate` 完全同一条路（快照、状态、错误码都只有一处实现）。
    # `min_tasks=1`：这次分解已经由上游运行做过，条数归那一步负责，这里不按生成口径重判。
    from app.api.plans.generation import validate_plan_endpoint

    outcome = validate_plan_endpoint(plan_id, min_tasks=1)
    payload = _load(plan_id)
    # 校验结论单独带出来：`plan.status` 是 valid/invalid，errors 让人知道为什么不能提交
    payload["validation"] = {
        "status": outcome.get("status"),
        "errors": outcome.get("errors") or [],
        "warnings": outcome.get("warnings") or [],
    }
    return payload


def _load(plan_id: str) -> dict:
    from app.api.plans.common import _load_plan

    return _load_plan(plan_id)


__all__ = ["plan_from_run"]
