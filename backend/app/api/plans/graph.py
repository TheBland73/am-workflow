"""图：手工边与编译。"""

from __future__ import annotations

from fastapi import HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanEdge,
)
from app.engine import plan_compile
from app.graph import document as graph_doc

from .common import (
    _error,
    router,
)
from .structure import (
    _ensure_plan_structure_editable,
)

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
    # 开发节点的切分口径：type = 一个「开发」节点挂全部任务；section = 每个设计章节一个开发节点
    group_by: str | None = None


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
    # 编译期的「口径不认识」要能让前端区分出来：重试同样参数没意义，得换口径。
    code = getattr(exc, "code", "") or "graph_invalid"
    if code != "invalid_group_by":
        code = "graph_invalid"
    return _error(
        400,
        code,
        str(exc),
        "Pick group_by=type or section, or fix the offending edge and try again.",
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

        existing = next(
            (
                edge
                for edge in graph_doc.load_document(s, plan)["edges"]
                if edge["from"] == payload.from_node
                and edge["to"] == payload.to_node
                and edge["kind"] == kind
            ),
            None,
        )
        if existing is not None:
            raise _error(
                409,
                "edge_exists",
                "This edge already exists",
                "Patch the existing edge instead of adding a duplicate.",
            )

        def change(document: dict) -> None:
            order_index = max(
                (int(edge["order_index"]) for edge in document["edges"]), default=0
            )
            document["edges"].append(
                {
                    "from": payload.from_node,
                    "to": payload.to_node,
                    "kind": kind,
                    "label": (payload.label or "").strip(),
                    "condition": (payload.condition or "").strip(),
                    "managed": False,
                    "order_index": order_index + 1,
                }
            )

        graph_doc.mutate_document(s, plan, change)
        plan.status = "editing"
        row = (
            s.query(PlanEdge)
            .filter(
                PlanEdge.plan_id == plan_id,
                PlanEdge.from_node == payload.from_node,
                PlanEdge.to_node == payload.to_node,
                PlanEdge.kind == kind,
            )
            .one()
        )
        return _edge_dict(row)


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

        def change(document: dict) -> None:
            document["edges"] = [
                edge
                for edge in document["edges"]
                if not (
                    edge["from"] == from_
                    and edge["to"] == to
                    and (not kind or edge["kind"] == kind)
                )
            ]

        before = len(graph_doc.load_document(s, plan)["edges"])
        graph_doc.mutate_document(s, plan, change)
        removed = before - len(graph_doc.load_document(s, plan)["edges"])
        s.flush()
        plan.status = "editing"
        return {"removed": removed}


@router.post("/plans/{plan_id}/compile")
def compile_plan_graph(plan_id: str, payload: PlanCompileBody | None = None) -> dict:
    """按节点类型编译成唯一形状：开发 =并行=> 校验 =校验=> 复核 =裁决=> 验收门 =通过=> 结束。

    校验节点驳回打回验收门，验收门驳回打回校验；``group_by="section"`` 时按设计章节
    拆成多个开发节点，默认 ``type`` 让整张图只有一个「开发」节点。
    """
    body = payload or PlanCompileBody()
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "Plan not found")
        _ensure_compilable(s, plan)
        try:
            return plan_compile.compile_plan(
                s,
                plan,
                force=body.force,
                layout=body.layout,
                group_by=body.group_by,
            )
        except ValueError as exc:
            raise _graph_error(exc) from exc
