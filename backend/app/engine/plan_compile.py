"""编排图编译（ORCH-02）的适配层：读库 → 交给纯计算层 → 写回库。

真正的推导在 ``app.engine.plan_graph``（纯函数，不碰 session）；这里只做三件事：
把 ORM 行转成纯数据、把结论写回、返回统计。

和生成计划的区别：这里不调模型、不掷骰子。同一份计划、同一批任务，编译出来的
节点、边、坐标永远一样，方便测试和回放。

设计原则是「只补不改」，但有三处例外（都是为了让画布等于运行图）：
- 编译托管的边（``managed=True``）按新计划刷新，多出来的直接删；手加的边永不动；
- 上一版按章节造的节点（``· QA Gate`` / ``Merge`` / 空车道）在空出来后退休；
- ``force=True`` 时把旧标题改回类型名（「模块划分（ui 行）」→「开发」）。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import Plan, PlanEdge, PlanNode, PlanTask
from app.engine import changelog
from app.engine.graph_spec import DEFAULT_TEMPLATE_KEY, structure_hash, to_graph_spec
from app.engine.plan_graph import (
    COLUMN_WIDTH,
    DEV_TYPE,
    EDGE_KINDS,
    FORWARD_KINDS,
    FRAME_TYPE_KEYS,
    GATE_TYPE,
    GROUP_BY,
    GUARD_TYPE,
    LANE_QA_SUFFIX,
    LANE_QA_TYPE,
    LANE_ROLE,
    LANE_TYPE,
    LAYOUT_KINDS,
    MAX_NAME,
    NON_LANE_TYPE_KEYS,
    ROW_HEIGHT,
    STAGE_TYPE,
    START_SPEC,
    Edge,
    EdgeState,
    NodeState,
    PlannedGraph,
    TaskState,
    find_cycle,
    plan_graph,
)
from app.graph import document as graph_doc

__all__ = [
    "COLUMN_WIDTH",
    "DEV_TYPE",
    "EDGE_KINDS",
    "FORWARD_KINDS",
    "FRAME_TYPE_KEYS",
    "GATE_TYPE",
    "GROUP_BY",
    "GUARD_TYPE",
    "LANE_QA_SUFFIX",
    "LANE_QA_TYPE",
    "LANE_ROLE",
    "LANE_TYPE",
    "LAYOUT_KINDS",
    "MAX_NAME",
    "NON_LANE_TYPE_KEYS",
    "ROW_HEIGHT",
    "STAGE_TYPE",
    "START_SPEC",
    "Edge",
    "GraphEdgeError",
    "compile_plan",
    "graph_spec",
    "validate_edge",
]

log = logging.getLogger("am-workflow.plan_compile")


def _check_state_contract(session: Session, plan_id: str, document: dict) -> None:
    """编译前的静态契约校验（P0-3 S4，ADR-0009 §5）。

    `strict` 下有问题就不许跑；`warn` 下只记一条（同一份计划的日志不会刷屏）。
    只报 error 级：`E-WRITE-NOBODY-READS` 是 warning，它常常只是「这条写没人读」。
    """
    from app import state_guard
    from app.engine import state_contract

    issues = state_contract.check(document, state_guard.declarations_map())
    errors = [item for item in issues if item.level == "error"]
    if not errors:
        return
    head = "；".join(str(item) for item in errors[:5])
    more = f"（另有 {len(errors) - 5} 条）" if len(errors) > 5 else ""
    # 编译发生在「边画边改」的路径上：这里只记不拦，真正的闸门在 run 启动前
    # （`api/runs` 建运行那一刻，见 `enforce_for_run`）。拦在这里等于每改一笔就报 400。
    log.warning("计划 %s 的状态契约有 %d 条 error：%s%s", plan_id, len(errors), head, more)


class GraphEdgeError(ValueError):
    """手加边的守卫错误：code 直接对应接口返回的业务错误码。"""

    def __init__(self, message: str, code: str = "graph_invalid") -> None:
        super().__init__(message)
        self.code = code


def compile_plan(
    session: Session,
    plan: Plan,
    *,
    force: bool = False,
    layout: bool = True,
    group_by: str | None = None,
) -> dict:
    """编译计划图：补齐节点骨架与编排边，返回统计。

    ``group_by`` 决定开发节点怎么拆：``type``（默认，一类型一节点）或 ``section``
    （一设计章节一条并行车道）。传了就写回 ``plan.graph_json``，画布下次打开用同一口径。

    force=True 时把编排边的标签/条件刷新回规范值、删除多余的托管边、把旧标题改回
    类型名（用户改过的边与坐标不受影响，手加边永远保留）。
    """
    plan_id = plan.id
    document = graph_doc.load_document(session, plan)
    mode = _group_by(plan, document, group_by)
    nodes, tasks, edges = _rows(session, plan_id)
    planned = _planned(nodes, tasks, edges, layout=layout, group_by=mode)

    # 1) 建节点。纯计算层按 next_node_uid 的规则预测了编号，这里核对一遍：
    #    正常情况下就是同一个号，万一库里有并发插入，用 uid_map 兜住。
    uid_map: dict[str, str] = {}
    for spec in planned.new_nodes:
        uid = spec.uid
        if any(node["uid"] == uid for node in document["nodes"]):
            uid = _free_uid(document)
        uid_map[spec.uid] = uid
        document["nodes"].append(
            {
                "uid": uid,
                "name": spec.name,
                "type_key": spec.type_key,
                "role_key": spec.role_key or "",
                "description": "",
                "order_index": len(document["nodes"]),
            }
        )

    def real(uid: str) -> str:
        return uid_map.get(uid, uid)

    # 2) 回填任务归属：下次编译按 node_uid 复用，不会越编越多
    #    （任务不是图，仍按行写；它通过 node_uid 挂在图上）
    for position, target in planned.assignments.items():
        tasks[position].node_uid = real(target)

    # 3) 退休不再属于这张图的旧骨架节点（只删空节点，带任务的留给用户决定）
    if planned.retire:
        wanted = {real(uid) for uid in planned.retire}
        busy = {task.node_uid for task in tasks if task.node_uid}
        retired = wanted - busy
        if retired:
            document["nodes"] = [
                node for node in document["nodes"] if node["uid"] not in retired
            ]
            document["edges"] = [
                edge
                for edge in document["edges"]
                if edge["from"] not in retired and edge["to"] not in retired
            ]
            document["layout"] = {
                uid: point
                for uid, point in document["layout"].items()
                if uid not in retired
            }

    # 4) 旧标题改回类型名：只改结构重排后的骨架与开发节点
    if force and planned.renames:
        wanted_names = {real(uid): name for uid, name in planned.renames.items()}
        for node in document["nodes"]:
            name = wanted_names.get(node["uid"])
            if name and node["name"] != name:
                node["name"] = name

    # 5) upsert 编排边；手加的边原样留着，托管的边按新计划裁剪
    by_key = {(edge["from"], edge["to"], edge["kind"]): edge for edge in document["edges"]}
    wanted_keys: set[tuple[str, str, str]] = set()
    for position, (from_node, to_node, kind, label, condition) in enumerate(planned.managed):
        key = (real(from_node), real(to_node), kind)
        wanted_keys.add(key)
        edge = by_key.get(key)
        if edge is None:
            edge = {
                "from": key[0],
                "to": key[1],
                "kind": kind,
                "label": label,
                "condition": condition,
                "managed": True,
                "order_index": position,
            }
            document["edges"].append(edge)
            by_key[key] = edge
            continue
        if force or not edge["label"]:
            edge["label"] = label
        if force or not edge["condition"]:
            edge["condition"] = condition
        edge["managed"] = True
        edge["order_index"] = position

    if force:
        document["edges"] = [
            edge
            for edge in document["edges"]
            if (edge["from"], edge["to"], edge["kind"]) in wanted_keys
            or edge["managed"] is False
        ]

    # 6) 结构换版就把机器排的旧坐标作废：图上节点都换了身份，留着旧列号只会把
    #    卡片钉在错误的行上（用户拖过的位置记在 options["dragged"] 里，照旧保留）。
    shape = structure_hash(document)
    options = document["options"]
    stale = options.get("shape") != shape or "shape" not in options
    dragged = {str(uid) for uid in (options.get("dragged") or [])}
    if force and stale:
        document["layout"] = {
            uid: point
            for uid, point in document["layout"].items()
            if uid in dragged
        }
    options["shape"] = shape

    # 7) 坐标：只填空值；force 重排时连机器排的旧列也一起改，用户拖过的位置始终不动
    if layout:
        for node_uid, (x, y) in planned.positions.items():
            uid = real(node_uid)
            if uid in dragged:
                continue
            if force or uid not in document["layout"]:
                document["layout"][uid] = [float(x), float(y)]

    graph_doc.save_document(session, plan, document)
    # P0-3 S4：编译是「这张图要跑」的唯一入口，静态校验放在这里——
    # 保存只做形状校验（用户边画边改，不该每一步都被契约拦住），真正要跑之前再对一遍声明。
    _check_state_contract(session, plan_id, document)

    rows = _plan_edges(session, plan_id)
    kinds = dict.fromkeys(EDGE_KINDS, 0)
    for edge in rows:
        kinds[edge.kind] = kinds.get(edge.kind, 0) + 1
    # 同一份计划重编译不产生新结构时 hash 不变，日志里能直接看出来
    log.info(
        "compiled plan=%s nodes=%d edges=%d group_by=%s hash=%s",
        plan_id,
        session.query(PlanNode).filter(PlanNode.plan_id == plan_id).count(),
        sum(kinds.values()),
        mode,
        shape,
    )
    node_total = session.query(PlanNode).filter(PlanNode.plan_id == plan_id).count()
    changelog.record(
        session,
        kind="plan",
        action="compiled",
        title=f"编译编排图：{node_total} 个节点 / {len(rows)} 条连线",
        plan_id=plan_id,
        detail="分组口径 " + ("按节点类型" if mode == "type" else "按设计章节")
        + "；"
        + "、".join(f"{kind} {count}" for kind, count in kinds.items() if count),
        actor="engine.compile",
    )
    return {
        "plan_id": plan_id,
        "nodes": node_total,
        "edges": len(rows),
        "kinds": kinds,
        "group_by": mode,
    }


def _group_by(plan: Plan, document: dict, group_by: str | None) -> str:
    """定分组口径：显式参数 > 真相里记的 > 默认按类型；选定后写回 ``document["options"]``。"""
    options = document["options"]
    mode = group_by or str(options.get("group_by") or "type")
    if mode not in GROUP_BY:
        raise GraphEdgeError(f"unsupported group_by: {mode}", "invalid_group_by")
    options["group_by"] = mode
    return mode


def _free_uid(document: dict) -> str:
    """并发插入时抢到的编号被别人占了：退到下一个空号。"""
    used: set[int] = set()
    for node in document["nodes"]:
        text = str(node.get("uid") or "")
        if text.startswith("N") and text[1:].isdigit():
            used.add(int(text[1:]))
    index = 1
    while index in used:
        index += 1
    return f"N{index}"


def graph_spec(
    session: Session,
    plan: Plan,
    *,
    template_key: str = DEFAULT_TEMPLATE_KEY,
) -> dict:
    """只读地导出图声明（与 ``am_contracts.GraphSpec`` 同构）。

    运行期要的只是「图 + 参数」，不必回库读 PlanNode/PlanEdge；这份声明就是那个
    交接面。它是 ``compile_plan`` 的纯导出，同一份计划两次调用结果相同。

    S4 起导出只认真相：``load_document`` 之后直接交给 ``to_graph_spec(document)``，
    不再先算一份 ``PlannedGraph`` 再拆——同一张图两套中间表示，就是「手工同构」。
    """
    document = graph_doc.load_document(session, plan)
    _group_by(plan, document, None)  # 校验分组口径合法（非法值抛 PlanGraphError）
    return to_graph_spec(document, template_key=template_key)


def _rows(
    session: Session, plan_id: str
) -> tuple[list[PlanNode], list[PlanTask], list[PlanEdge]]:
    return (
        _plan_nodes(session, plan_id),
        _plan_tasks(session, plan_id),
        _plan_edges(session, plan_id),
    )


def _planned(
    nodes: list[PlanNode],
    tasks: list[PlanTask],
    edges: list[PlanEdge],
    *,
    layout: bool,
    group_by: str = "type",
) -> PlannedGraph:
    """把 ORM 行摊成纯数据，交给纯计算层。"""
    return plan_graph(
        [
            NodeState(
                uid=node.node_uid,
                type_key=node.type_key,
                name=node.name,
                role_key=node.role_key,
                x=node.x,
                y=node.y,
            )
            for node in nodes
        ],
        [
            TaskState(
                index=position,
                node_uid=task.node_uid,
                design_section=task.design_section,
            )
            for position, task in enumerate(tasks)
        ],
        [
            EdgeState(
                index=position,
                from_node=edge.from_node,
                to_node=edge.to_node,
                kind=edge.kind,
                label=edge.label or "",
                condition=edge.condition or "",
            )
            for position, edge in enumerate(edges)
        ],
        layout=layout,
        group_by=group_by,
    )


def validate_edge(
    session: Session,
    plan_id: str,
    *,
    from_node: str,
    to_node: str,
    kind: str,
) -> None:
    """手加边之前的守卫：非法类型、自环、成环都抛 ValueError。

    重复边（唯一键冲突）由调用方按 409 处理，不在这里判。
    """
    if kind not in EDGE_KINDS:
        raise GraphEdgeError(f"unsupported edge kind: {kind}", "invalid_edge_kind")
    if from_node == to_node:
        raise GraphEdgeError(
            f"self-loop edge is not allowed: {from_node} -> {to_node}", "self_loop"
        )
    known = {
        uid
        for (uid,) in session.query(PlanNode.node_uid)
        .filter(PlanNode.plan_id == plan_id)
        .all()
    }
    for uid in (from_node, to_node):
        if uid not in known:
            raise GraphEdgeError(f"unknown node: {uid}", "unknown_node")
    pairs = [(from_node, to_node)] if kind in FORWARD_KINDS else []
    for edge in _plan_edges(session, plan_id):
        if edge.kind in FORWARD_KINDS:
            pairs.append((edge.from_node, edge.to_node))
    cycle = find_cycle(pairs)
    if cycle:
        raise GraphEdgeError(
            "cycle in flow/parallel/join edges: " + " -> ".join(cycle), "edge_cycle"
        )


# ---------------------------------------------------------------- 读库


def _plan_nodes(session: Session, plan_id: str) -> list[PlanNode]:
    return (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan_id)
        .order_by(PlanNode.order_index, PlanNode.id)
        .all()
    )


def _plan_tasks(session: Session, plan_id: str) -> list[PlanTask]:
    return (
        session.query(PlanTask)
        .filter(PlanTask.plan_id == plan_id)
        .order_by(PlanTask.order_index, PlanTask.id)
        .all()
    )


def _plan_edges(session: Session, plan_id: str) -> list[PlanEdge]:
    return (
        session.query(PlanEdge)
        .filter(PlanEdge.plan_id == plan_id)
        .order_by(PlanEdge.order_index, PlanEdge.id)
        .all()
    )

