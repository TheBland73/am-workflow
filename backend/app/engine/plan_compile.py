"""编排图编译（ORCH-02）：把设计章节装配成一张可并行、可回退的节点图。

和生成计划的区别：这里不调模型、不掷骰子。同一份计划、同一批任务，编译出来的
节点、边、坐标永远一样，方便测试和回放。

设计原则是「只补不改」：
- 已有节点一律复用，uid / 名字 / 类型都不动；
- 用户拖过的坐标（x/y 非空）不覆盖；
- 手加的边一律保留，只把编排自己该有的边 upsert 进去。
"""
from __future__ import annotations

import re
from collections import OrderedDict

from sqlalchemy.orm import Session

from app.db.models import Plan, PlanEdge, PlanNode, PlanTask
from app.engine import plan_nodes as node_layer
from app.engine.plan_nodes import clean_name
from app.engine.roles import catalog as role_catalog

# 边类型：flow/parallel/join 是前行边，rework/reject/approve 是合法的回退边
EDGE_KINDS = ("flow", "parallel", "join", "rework", "reject", "approve")
FORWARD_KINDS = frozenset({"flow", "parallel", "join"})
# 排版时 approve 也当前行边算（人审通过 → 结束），否则 End 会被排到第 0 列；
# rework/reject 是真正的回退边，排版必须忽略，不然判定节点会跑到人审后面。
LAYOUT_KINDS = FORWARD_KINDS | {"approve"}

LANE_TYPE = "exec.dev"
LANE_ROLE = "dev_implementer"
# 每条车道配一个独立 QA 门：异构模型防御要求不同 QA 节点绑不同底层模型。
# 用 judge.sqa（SQA Reviewer，rubric 判据，模型评审），而不是 judge.gate
# （Command Gate，exit_code 判据，只跑一条命令）——车道 QA 要看的是实现是否
# 满足验收，不是某个命令退出码。
LANE_QA_TYPE = "judge.sqa"
LANE_QA_SUFFIX = "· QA Gate"
MAX_NAME = 60

# 画布网格：列宽 220，行高 96，前端按这个比例画连线
COLUMN_WIDTH = 220
ROW_HEIGHT = 96

# 骨架节点：Start 第一个建，保证新计划里它就是 N1
START_SPEC = ("entry.start", "Start")
TAIL_SPEC = (
    ("control.merger", "Merge"),
    ("judge.senior", "Spec Integrity Guard"),
    ("human.gate", "Acceptance Gate"),
    ("entry.end", "End"),
)
FRAME_TYPE_KEYS = frozenset([START_SPEC[0], *(type_key for type_key, _name in TAIL_SPEC)])
# 车道判定只看这两类以外的节点：骨架节点与车道 QA 门都不能被当成车道
NON_LANE_TYPE_KEYS = FRAME_TYPE_KEYS | {LANE_QA_TYPE}

# (from, to, kind, label, condition)
Edge = tuple[str, str, str, str, str]

_UID_NUMBER = re.compile(r"^N(\d+)$")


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
) -> dict:
    """编译计划图：补齐节点骨架与编排边，返回统计。

    force=True 时把编排边的标签/条件刷新回规范值（用户改过的会被覆盖），
    force=False 只填空值，保留人工改动。
    """
    plan_id = plan.id
    nodes = _plan_nodes(session, plan_id)
    tasks = _plan_tasks(session, plan_id)

    start = _frame_node(session, plan_id, START_SPEC[0], START_SPEC[1], nodes)
    lanes = _lane_nodes(session, plan_id, nodes, tasks)
    merge = _frame_node(session, plan_id, TAIL_SPEC[0][0], TAIL_SPEC[0][1], nodes)
    judge = _frame_node(session, plan_id, TAIL_SPEC[1][0], TAIL_SPEC[1][1], nodes)
    gate = _frame_node(session, plan_id, TAIL_SPEC[2][0], TAIL_SPEC[2][1], nodes)
    end = _frame_node(session, plan_id, TAIL_SPEC[3][0], TAIL_SPEC[3][1], nodes)

    # QA 门在骨架之后建：否则会被 _lane_nodes 当成普通车道收进去
    qa_nodes = _lane_qa_nodes(session, plan_id, nodes, lanes)

    shape = _shape(start, lanes, qa_nodes, merge, judge, gate, end)
    existing = _plan_edges(session, plan_id)
    managed = {(from_node, to_node, kind) for from_node, to_node, kind, _l, _c in shape}
    manual: list[Edge] = [
        (edge.from_node, edge.to_node, edge.kind, edge.label, edge.condition)
        for edge in existing
        if (edge.from_node, edge.to_node, edge.kind) not in managed
    ]

    # 校验放在写库之前：成环/自环/重复都会抛 ValueError，事务回滚不留半张图
    _validate_edges([*shape, *manual])

    by_key = {(edge.from_node, edge.to_node, edge.kind): edge for edge in existing}
    for index, (from_node, to_node, kind, label, condition) in enumerate(shape):
        edge = by_key.get((from_node, to_node, kind))
        if edge is None:
            session.add(
                PlanEdge(
                    plan_id=plan_id,
                    from_node=from_node,
                    to_node=to_node,
                    kind=kind,
                    label=label,
                    condition=condition,
                    order_index=index,
                )
            )
            continue
        if force or not edge.label:
            edge.label = label
        if force or not edge.condition:
            edge.condition = condition
        edge.order_index = index

    session.flush()

    if layout:
        _apply_layout(nodes, [*shape, *manual])

    rows = _plan_edges(session, plan_id)
    kinds = {kind: 0 for kind in EDGE_KINDS}
    for edge in rows:
        kinds[edge.kind] = kinds.get(edge.kind, 0) + 1
    return {
        "plan_id": plan_id,
        "nodes": session.query(PlanNode).filter(PlanNode.plan_id == plan_id).count(),
        "edges": len(rows),
        "kinds": kinds,
    }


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
    cycle = _find_cycle(pairs)
    if cycle:
        raise GraphEdgeError(
            "cycle in flow/parallel/join edges: " + " -> ".join(cycle), "edge_cycle"
        )


# ---------------------------------------------------------------- 节点装配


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


def _frame_node(
    session: Session, plan_id: str, type_key: str, name: str, nodes: list[PlanNode]
) -> PlanNode:
    """骨架节点按类型复用：同一个计划里同类节点只认第一个，多余的当普通车道。"""
    for node in nodes:
        if node.type_key == type_key:
            return node
    node = node_layer.create_node(session, plan_id, name=name, type_key=type_key)
    nodes.append(node)
    return node


def _lane_role(type_key: str) -> str:
    # 角色目录里没有 dev_implementer，落回 exec.dev 的默认角色 dev，保证流程能解析角色
    spec = role_catalog.get_role(LANE_ROLE)
    if spec is not None:
        return spec.role_key
    return role_catalog.role_for_type_key(type_key)


def _lane_name(section: str | None) -> str:
    text = clean_name(section, "Unassigned")[:MAX_NAME].strip()
    return text or "Unassigned"


def _lane_nodes(
    session: Session, plan_id: str, nodes: list[PlanNode], tasks: list[PlanTask]
) -> list[PlanNode]:
    """推导车道：一个设计章节一条车道，任务已绑节点就复用那个节点。"""
    frame_uids = {node.node_uid for node in nodes if node.type_key in NON_LANE_TYPE_KEYS}
    by_uid = {node.node_uid: node for node in nodes}
    lanes: list[PlanNode] = []
    seen: set[str] = set()

    def add(node: PlanNode) -> None:
        if node.node_uid in frame_uids or node.node_uid in seen:
            return
        seen.add(node.node_uid)
        lanes.append(node)

    # 1) 任务已经指向节点：直接复用，不再造同名节点
    for task in tasks:
        node = by_uid.get(task.node_uid or "")
        if node is not None:
            add(node)

    by_name: dict[str, PlanNode] = {}
    for node in nodes:
        key = clean_name(node.name, "")
        if not key or node.node_uid in frame_uids or node.node_uid in seen or key in by_name:
            continue
        by_name[key] = node
    # 已经有任务指过的车道也按名字登记：同章节的散任务要并进同一条车道，不能又开一条
    lane_by_name: dict[str, PlanNode] = {}
    for node in lanes:
        lane_by_name.setdefault(clean_name(node.name, ""), node)

    # 2) 还没归属的任务按章节聚合（保持文档顺序），同名节点优先复用
    groups: "OrderedDict[str, list[PlanTask]]" = OrderedDict()
    for task in tasks:
        if task.node_uid and task.node_uid in by_uid:
            continue
        groups.setdefault(clean_name(task.design_section, ""), []).append(task)
    for section, members in groups.items():
        name = _lane_name(section)
        node = by_name.get(name) or lane_by_name.get(name)
        if node is None:
            node = node_layer.create_node(
                session,
                plan_id,
                name=name,
                type_key=LANE_TYPE,
                role_key=_lane_role(LANE_TYPE),
            )
            nodes.append(node)
        add(node)
        lane_by_name.setdefault(name, node)
        # 回填归属：下次编译按 node_uid 复用，不会越编越多
        for task in members:
            task.node_uid = node.node_uid

    # 3) 剩下的既有节点也接进图，避免画布上出现悬空节点
    for node in nodes:
        add(node)
    return lanes


def _qa_name(lane: PlanNode) -> str:
    base = clean_name(lane.name, "Lane")[: MAX_NAME - len(LANE_QA_SUFFIX)]
    return f"{base}{LANE_QA_SUFFIX}".strip()


def _lane_qa_nodes(
    session: Session, plan_id: str, nodes: list[PlanNode], lanes: list[PlanNode]
) -> list[PlanNode]:
    """每条车道配一个独立 QA 门，按名字复用——重编译不会越编越多。

    这些门是异构模型防御的落点：同一条链路上的多个判定节点应当绑不同供应商/模型。
    """
    by_name = {node.name: node for node in nodes if node.type_key == LANE_QA_TYPE}
    qa_nodes: list[PlanNode] = []
    for lane in lanes:
        name = _qa_name(lane)
        node = by_name.get(name)
        if node is None:
            node = node_layer.create_node(
                session,
                plan_id,
                name=name,
                type_key=LANE_QA_TYPE,
                role_key=role_catalog.role_for_type_key(LANE_QA_TYPE),
            )
            nodes.append(node)
            by_name[name] = node
        qa_nodes.append(node)
    return qa_nodes


# ---------------------------------------------------------------- 边装配


def _shape(
    start: PlanNode,
    lanes: list[PlanNode],
    qa_nodes: list[PlanNode],
    merge: PlanNode,
    judge: PlanNode,
    gate: PlanNode,
    end: PlanNode,
) -> list[Edge]:
    """固定的编排形状：扇出 → 各车道自检 → 汇合 → 交叉判定 → 人审 → 结束，外加回退与驳回。"""
    shape: list[Edge] = []
    for lane in lanes:
        shape.append((start.node_uid, lane.node_uid, "parallel", "FAN-OUT", ""))
    for lane, qa in zip(lanes, qa_nodes):
        shape.append((lane.node_uid, qa.node_uid, "flow", "REVIEW", ""))
    for qa in qa_nodes:
        shape.append((qa.node_uid, merge.node_uid, "join", "JOIN", ""))
    shape.append((merge.node_uid, judge.node_uid, "flow", "LOGIC", ""))
    shape.append((judge.node_uid, gate.node_uid, "flow", "LOGIC", ""))
    shape.append((gate.node_uid, end.node_uid, "approve", "APPROVE", "gate == approved"))
    for lane, qa in zip(lanes, qa_nodes):
        shape.append((qa.node_uid, lane.node_uid, "rework", "REWORK", "verdict == block"))
    for lane in lanes:
        shape.append(
            (judge.node_uid, lane.node_uid, "rework", "REWORK", "verdict == block")
        )
    shape.append((gate.node_uid, judge.node_uid, "reject", "REJECT", "gate == rejected"))
    return shape


def _validate_edges(edges: list[Edge]) -> None:
    seen: set[tuple[str, str, str]] = set()
    for from_node, to_node, kind, _label, _condition in edges:
        if kind not in EDGE_KINDS:
            raise ValueError(f"unsupported edge kind: {kind}")
        if from_node == to_node:
            raise ValueError(f"self-loop edge is not allowed: {from_node} -> {to_node}")
        key = (from_node, to_node, kind)
        if key in seen:
            raise ValueError(f"duplicate edge: {from_node} -> {to_node} ({kind})")
        seen.add(key)
    cycle = _find_cycle(
        [
            (from_node, to_node)
            for from_node, to_node, kind, _label, _condition in edges
            if kind in FORWARD_KINDS
        ]
    )
    if cycle:
        raise ValueError("cycle in flow/parallel/join edges: " + " -> ".join(cycle))


def _uid_key(uid: str) -> tuple[int, int, str]:
    match = _UID_NUMBER.match(uid or "")
    if match:
        return (0, int(match.group(1)), uid)
    return (1, 0, uid or "")


def _find_cycle(pairs: list[tuple[str, str]]) -> list[str] | None:
    """迭代式 DFS 找环，返回环上的节点链（首尾相同），没有环返回 None。"""
    adjacency: dict[str, list[str]] = {}
    for from_node, to_node in pairs:
        adjacency.setdefault(from_node, []).append(to_node)
        adjacency.setdefault(to_node, [])
    color: dict[str, int] = {}
    path: list[str] = []
    for root in sorted(adjacency, key=_uid_key):
        if color.get(root, 0):
            continue
        color[root] = 1
        path.append(root)
        stack: list[tuple[str, object]] = [
            (root, iter(sorted(adjacency[root], key=_uid_key)))
        ]
        while stack:
            node, children = stack[-1]
            descended = False
            for child in children:  # type: ignore[union-attr]
                state = color.get(child, 0)
                if state == 0:
                    color[child] = 1
                    path.append(child)
                    stack.append((child, iter(sorted(adjacency[child], key=_uid_key))))
                    descended = True
                    break
                if state == 1:
                    return [*path[path.index(child) :], child]
            if not descended:
                color[node] = 2
                path.pop()
                stack.pop()
    return None


# ---------------------------------------------------------------- 布局


def _apply_layout(nodes: list[PlanNode], edges: list[Edge]) -> None:
    """按拓扑深度分列、列内排行；只填空坐标，用户拖过的位置不动。"""
    uids = [node.node_uid for node in nodes]
    index = {uid: position for position, uid in enumerate(uids)}
    adjacency: dict[str, list[str]] = {uid: [] for uid in uids}
    indegree = {uid: 0 for uid in uids}
    for from_node, to_node, kind, _label, _condition in edges:
        if kind not in LAYOUT_KINDS:
            continue
        if from_node not in indegree or to_node not in indegree:
            continue
        adjacency[from_node].append(to_node)
        indegree[to_node] += 1

    depth = {uid: 0 for uid in uids}
    ready = sorted([uid for uid in uids if indegree[uid] == 0], key=_uid_key)
    while ready:
        uid = ready.pop(0)
        for target in sorted(adjacency[uid], key=_uid_key):
            depth[target] = max(depth[target], depth[uid] + 1)
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
                ready.sort(key=_uid_key)

    rows: dict[int, int] = {}
    for node in sorted(nodes, key=lambda item: index.get(item.node_uid, 0)):
        column = depth.get(node.node_uid, 0)
        row = rows.get(column, 0)
        rows[column] = row + 1
        if node.x is None:
            node.x = float(column * COLUMN_WIDTH)
        if node.y is None:
            node.y = float(row * ROW_HEIGHT)
