"""把一次运行导成「图 + 参数 + 预算」的声明（与契约包的 ``RunSpec`` 同构）。

形状对齐 `packages/py/contracts/src/am_contracts/harness.py`：

    RunSpec:
        run_id: str
        graph: GraphSpec
        params: Mapping[str, Any]
        budget_tokens: int | None

为什么需要它：换芯（W5）之后，执行内核只需要「图 + 参数」就能起跑，
不必回库读 ``PlanNode`` / ``PlanEdge`` / ``Node`` 三张表。这份声明就是那个交接面，
也是双跑对账（同一份 RunSpec 分别喂旧内核与新内核）的输入。

**只读**：这里只查库、不写库。运行的 ``definition_hash`` 在 ``create_run`` 时已经落库，
这里优先沿用它，没有才按图体现算一个——两者对同一份定义应当相等，
不等说明运行创建后有东西被改过，这种不一致由 ``tools/doc_drift.py`` 那一类只读比对去报，
不在导出时抛异常。

节点 uid 用 ``Node.node_key``：运行期一切引用（``deps_json``、``Gate.node_key``、
``NodeAttempt``、``Manifest``）都用它，换成别的编号会让声明失去可对账性。
坐标不导出（运行期不画图）：``x``/``y`` 恒为 ``None``，与契约里的可选字段一致。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Node, PlanEdge, Run
from app.engine.graph_spec import DEFAULT_TEMPLATE_KEY, content_hash, validate_spec

__all__ = [
    "DEFAULT_EDGE_KIND",
    "RUN_SPEC_KEYS",
    "RunSpecError",
    "build_run_spec",
]

# 与 am_contracts.RunSpec 的字段一一对应；改契约必须同步这里
RUN_SPEC_KEYS = ("run_id", "graph", "params", "budget_tokens")

#: ``deps_json`` 不带边类型时的默认值。模板直跑的运行没有 PlanEdge 可查，
#: 依赖关系一律按前行边处理——回退边只有编排计划才有。
DEFAULT_EDGE_KIND = "flow"


class RunSpecError(ValueError):
    """导不出运行声明：运行不存在，或这个运行没有任何节点。"""


def build_run_spec(
    session: Session,
    run_id: str,
    *,
    template_key: str = DEFAULT_TEMPLATE_KEY,
) -> dict[str, Any]:
    """只读地导出运行声明。同一份库状态下两次调用结果完全相同。"""
    run = session.get(Run, run_id)
    if run is None:
        raise RunSpecError(f"运行不存在：{run_id}")

    rows = (
        session.query(Node)
        .filter(Node.run_id == run_id)
        .order_by(Node.order_index, Node.id)
        .all()
    )
    if not rows:
        raise RunSpecError(f"运行没有任何节点：{run_id}")

    nodes = [
        {
            "uid": row.node_key,
            "name": row.name,
            "type_key": row.type,
            "role_key": _role_of(row),
            "x": None,
            "y": None,
        }
        for row in rows
    ]
    graph_body = {
        "template_key": template_key,
        "nodes": nodes,
        "edges": _edges(session, run, rows),
        "phases": _phases(rows),
    }
    graph = {
        **graph_body,
        "definition_hash": run.definition_hash or content_hash(graph_body),
    }
    return {
        "run_id": run_id,
        "graph": validate_spec(graph),
        "params": dict(run.config_json or {}),
        "budget_tokens": run.budget_tokens or None,
    }


def _role_of(row: Node) -> str:
    """角色键在 ``assignee_json`` 里（``role_key`` 或旧的 ``role``），都没有就是空串。"""
    assignee = row.assignee_json or {}
    role = assignee.get("role_key") or assignee.get("role") or ""
    return str(role)


def _edges(session: Session, run: Run, rows: list[Node]) -> list[dict[str, Any]]:
    """边来源有两处，按优先级取：

    1. 计划编译出来的 ``PlanEdge``（带 kind / label / condition，含 rework / reject / approve）；
    2. ``Node.deps_json``（模板直跑的运行只有依赖，没有边类型）。

    两者都过滤到本运行的节点集合内——历史计划里可能有已删节点的悬挂边。
    """
    known = {row.node_key for row in rows}
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    if run.plan_id:
        plan_edges = (
            session.query(PlanEdge)
            .filter(PlanEdge.plan_id == run.plan_id)
            .order_by(PlanEdge.order_index, PlanEdge.id)
            .all()
        )
        for edge in plan_edges:
            if edge.from_node not in known or edge.to_node not in known:
                continue
            key = (edge.from_node, edge.to_node, edge.kind)
            if key in seen:
                continue
            seen.add(key)
            edges.append(
                {
                    "from": edge.from_node,
                    "to": edge.to_node,
                    "kind": edge.kind,
                    "label": edge.label or "",
                    "condition": edge.condition or "",
                }
            )

    covered = {(item["from"], item["to"]) for item in edges}
    for row in rows:
        for dep in row.deps_json or []:
            from_node = str(dep)
            if from_node not in known or from_node == row.node_key:
                continue
            if (from_node, row.node_key) in covered:
                continue
            covered.add((from_node, row.node_key))
            edges.append(
                {
                    "from": from_node,
                    "to": row.node_key,
                    "kind": DEFAULT_EDGE_KIND,
                    "label": "",
                    "condition": "",
                }
            )
    return edges


def _phases(rows: list[Node]) -> list[dict[str, Any]]:
    """按落库的 ``wave`` 分层；没有 wave 的老运行全部算第 1 层。

    层号就是旧内核的 super-step：同一层可并发，层与层之间是屏障。
    """
    buckets: dict[int, list[str]] = {}
    for row in rows:
        level = row.wave if isinstance(row.wave, int) and row.wave > 0 else 1
        buckets.setdefault(level, []).append(row.node_key)
    return [
        {"index": level, "nodes": sorted(uids)} for level, uids in sorted(buckets.items())
    ]
