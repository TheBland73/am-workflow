"""计划图的纯计算层：给定节点与任务，算出该有的节点、边与坐标，不碰数据库。

这一层没有 session、没有模型调用、没有随机，同一份输入永远得到同一份输出——
所以它能脱离数据库单测（``backend/tests/test_plan_graph.py`` 就是纯数据驱动），
也是以后把图编译交给 ``GraphSpec`` 的落点。

调用关系：``plan_compile.compile_plan()`` 负责读库、调这里算、再把结果写回库。
这里只做三件事：推导车道 → 装配编排边 → 排坐标。
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field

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


@dataclass(frozen=True, slots=True)
class NodeState:
    """一个既有节点的只读快照——不含 SQLAlchemy 对象，纯数据。"""

    uid: str
    type_key: str
    name: str
    role_key: str | None = None
    x: float | None = None
    y: float | None = None


@dataclass(frozen=True, slots=True)
class TaskState:
    """一个任务的归属现状。``index`` 是它在计划里的位置，用来回填。"""

    index: int
    node_uid: str | None = None
    design_section: str | None = None


@dataclass(frozen=True, slots=True)
class EdgeState:
    """一条既有边。``index`` 是它在该计划边序列里的位置，用来回写。"""

    index: int
    from_node: str
    to_node: str
    kind: str
    label: str = ""
    condition: str = ""

    def as_tuple(self) -> Edge:
        return (self.from_node, self.to_node, self.kind, self.label, self.condition)


@dataclass(frozen=True, slots=True)
class NewNode:
    """待建的节点。``uid`` 是按 ``next_node_uid`` 的规则预测出来的编号。"""

    uid: str
    name: str
    type_key: str
    role_key: str | None = None


@dataclass(slots=True)
class PlannedGraph:
    """一次编译的全部结论——适配层照着它写库即可。"""

    nodes: list[NodeState] = field(default_factory=list)
    new_nodes: list[NewNode] = field(default_factory=list)
    managed: list[Edge] = field(default_factory=list)
    manual: list[EdgeState] = field(default_factory=list)
    assignments: dict[int, str] = field(default_factory=dict)
    positions: dict[str, tuple[float, float]] = field(default_factory=dict)
    lanes: list[str] = field(default_factory=list)

    @property
    def all_edges(self) -> list[Edge]:
        return [*self.managed, *(edge.as_tuple() for edge in self.manual)]


class PlanGraphError(ValueError):
    """图结构不合法（自环 / 重复边 / 前行边成环）。"""


def plan_graph(
    nodes: list[NodeState],
    tasks: list[TaskState],
    edges: list[EdgeState] | None = None,
    *,
    layout: bool = True,
) -> PlannedGraph:
    """按「扇出 → 车道自检 → 汇合 → 交叉判定 → 人审 → 结束」装配整张图。

    只补不改：已有节点一律复用，用户的坐标不动，手加的边全部保留。
    """
    existing_edges = list(edges or [])
    builder = _Builder(list(nodes))
    start = builder.frame(*START_SPEC)
    lanes = builder.lanes(tasks)
    merge = builder.frame(*TAIL_SPEC[0])
    judge = builder.frame(*TAIL_SPEC[1])
    gate = builder.frame(*TAIL_SPEC[2])
    end = builder.frame(*TAIL_SPEC[3])
    # QA 门在骨架之后建：否则会被当普通车道收进去
    qa_nodes = builder.lane_qa_nodes(lanes)

    tail = (merge.uid, judge.uid, gate.uid, end.uid)
    managed = _shape(start.uid, lanes, qa_nodes, tail)
    managed_keys = {(from_node, to_node, kind) for from_node, to_node, kind, _l, _c in managed}
    manual = [
        edge
        for edge in existing_edges
        if (edge.from_node, edge.to_node, edge.kind) not in managed_keys
    ]

    # 校验放在写库之前：适配层拿到异常就回滚，不会留半张图
    _validate_edges([*managed, *(edge.as_tuple() for edge in manual)])

    planned = PlannedGraph(
        nodes=builder.all_nodes(),
        new_nodes=builder.created,
        managed=managed,
        manual=manual,
        assignments=builder.assignments,
        lanes=[node.uid for node in lanes],
    )
    if layout:
        planned.positions = _layout(builder.all_nodes(), planned.all_edges)
    return planned


# ---------------------------------------------------------------- 装配实现


class _Builder:
    """把「复用或新建」抽出来：所有节点（既有 + 新建）统一成 NodeState。"""

    def __init__(self, nodes: list[NodeState]) -> None:
        self.nodes = nodes
        self.created: list[NewNode] = []
        self.assignments: dict[int, str] = {}
        self._used = {
            int(match.group(1)) for node in nodes if (match := _UID_NUMBER.match(node.uid or ""))
        }

    # -- 基础操作 --------------------------------------------------
    def _next_uid(self) -> str:
        index = 1
        while index in self._used:
            index += 1
        self._used.add(index)
        return f"N{index}"

    def add(
        self,
        *,
        name: str,
        type_key: str,
        role_key: str | None = None,
    ) -> NodeState:
        uid = self._next_uid()
        node = NodeState(uid=uid, type_key=type_key, name=name, role_key=role_key)
        self.nodes.append(node)
        self.created.append(
            NewNode(uid=uid, name=name, type_key=type_key, role_key=role_key)
        )
        return node

    def frame(self, type_key: str, name: str) -> NodeState:
        """骨架节点按类型复用：同类节点只认第一个。"""
        for node in self.nodes:
            if node.type_key == type_key:
                return node
        return self.add(name=name, type_key=type_key)

    def all_nodes(self) -> list[NodeState]:
        return list(self.nodes)

    # -- 车道 ------------------------------------------------------
    def lanes(self, tasks: list[TaskState]) -> list[NodeState]:
        """推导车道：一个设计章节一条车道，任务已绑节点就复用那个节点。"""
        frame_uids = {node.uid for node in self.nodes if node.type_key in NON_LANE_TYPE_KEYS}
        by_uid = {node.uid: node for node in self.nodes}
        lanes: list[NodeState] = []
        seen: set[str] = set()

        def add(node: NodeState) -> None:
            if node.uid in frame_uids or node.uid in seen:
                return
            seen.add(node.uid)
            lanes.append(node)

        # 1) 任务已经指向节点：直接复用，不再造同名节点
        for task in tasks:
            node = by_uid.get(task.node_uid or "")
            if node is not None:
                add(node)

        by_name: dict[str, NodeState] = {}
        for node in self.nodes:
            key = clean_name(node.name, "")
            if not key or node.uid in frame_uids or node.uid in seen or key in by_name:
                continue
            by_name[key] = node
        # 已经有任务指过的车道也按名字登记：同章节的散任务要并进同一条车道
        lane_by_name: dict[str, NodeState] = {}
        for node in lanes:
            lane_by_name.setdefault(clean_name(node.name, ""), node)

        # 2) 还没归属的任务按章节聚合（保持文档顺序），同名节点优先复用
        groups: OrderedDict[str, list[TaskState]] = OrderedDict()
        for task in tasks:
            if task.node_uid and task.node_uid in by_uid:
                continue
            groups.setdefault(clean_name(task.design_section, ""), []).append(task)
        for section, members in groups.items():
            name = _lane_name(section)
            node = by_name.get(name) or lane_by_name.get(name)
            if node is None:
                node = self.add(
                    name=name, type_key=LANE_TYPE, role_key=_lane_role(LANE_TYPE)
                )
            add(node)
            lane_by_name.setdefault(name, node)
            # 回填归属：下次编译按 node_uid 复用，不会越编越多
            for task in members:
                self.assignments[task.index] = node.uid

        # 3) 剩下的既有节点也接进图，避免画布上出现悬空节点
        for node in list(self.nodes):
            add(node)
        return lanes

    def lane_qa_nodes(self, lanes: list[NodeState]) -> list[NodeState]:
        """每条车道配一个独立 QA 门，按名字复用——重编译不会越编越多。"""
        by_name = {node.name: node for node in self.nodes if node.type_key == LANE_QA_TYPE}
        qa_nodes: list[NodeState] = []
        for lane in lanes:
            name = _qa_name(lane)
            node = by_name.get(name)
            if node is None:
                node = self.add(
                    name=name,
                    type_key=LANE_QA_TYPE,
                    role_key=role_catalog.role_for_type_key(LANE_QA_TYPE),
                )
                by_name[name] = node
            qa_nodes.append(node)
        return qa_nodes


def _lane_role(type_key: str) -> str:
    # 角色目录里没有 dev_implementer，落回 exec.dev 的默认角色 dev，保证流程能解析角色
    spec = role_catalog.get_role(LANE_ROLE)
    if spec is not None:
        return spec.role_key
    return role_catalog.role_for_type_key(type_key)


def _lane_name(section: str | None) -> str:
    text = clean_name(section, "Unassigned")[:MAX_NAME].strip()
    return text or "Unassigned"


def _qa_name(lane: NodeState) -> str:
    base = clean_name(lane.name, "Lane")[: MAX_NAME - len(LANE_QA_SUFFIX)]
    return f"{base}{LANE_QA_SUFFIX}".strip()


def _shape(
    start: str,
    lanes: list[NodeState],
    qa_nodes: list[NodeState],
    tail: tuple[str, str, str, str],
) -> list[Edge]:
    """固定的编排形状：扇出 → 各车道自检 → 汇合 → 交叉判定 → 人审 → 结束，外加回退与驳回。"""
    merge, judge, gate, end = tail
    shape: list[Edge] = []
    for lane in lanes:
        shape.append((start, lane.uid, "parallel", "FAN-OUT", ""))
    for lane, qa in zip(lanes, qa_nodes, strict=True):
        shape.append((lane.uid, qa.uid, "flow", "REVIEW", ""))
    for qa in qa_nodes:
        shape.append((qa.uid, merge, "join", "JOIN", ""))
    shape.append((merge, judge, "flow", "LOGIC", ""))
    shape.append((judge, gate, "flow", "LOGIC", ""))
    shape.append((gate, end, "approve", "APPROVE", "gate == approved"))
    for lane, qa in zip(lanes, qa_nodes, strict=True):
        shape.append((qa.uid, lane.uid, "rework", "REWORK", "verdict == block"))
    for lane in lanes:
        shape.append((judge, lane.uid, "rework", "REWORK", "verdict == block"))
    shape.append((gate, judge, "reject", "REJECT", "gate == rejected"))
    return shape


def _validate_edges(edges: list[Edge]) -> None:
    seen: set[tuple[str, str, str]] = set()
    for from_node, to_node, kind, _label, _condition in edges:
        if kind not in EDGE_KINDS:
            raise PlanGraphError(f"unsupported edge kind: {kind}")
        if from_node == to_node:
            raise PlanGraphError(f"self-loop edge is not allowed: {from_node} -> {to_node}")
        key = (from_node, to_node, kind)
        if key in seen:
            raise PlanGraphError(f"duplicate edge: {from_node} -> {to_node} ({kind})")
        seen.add(key)
    cycle = find_cycle(
        [
            (from_node, to_node)
            for from_node, to_node, kind, _label, _condition in edges
            if kind in FORWARD_KINDS
        ]
    )
    if cycle:
        raise PlanGraphError("cycle in flow/parallel/join edges: " + " -> ".join(cycle))


def _uid_key(uid: str) -> tuple[int, int, str]:
    match = _UID_NUMBER.match(uid or "")
    if match:
        return (0, int(match.group(1)), uid)
    return (1, 0, uid or "")


def find_cycle(pairs: list[tuple[str, str]]) -> list[str] | None:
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


def _layout(nodes: list[NodeState], edges: list[Edge]) -> dict[str, tuple[float, float]]:
    """按拓扑深度分列、列内排行。只算位置，是否落地由适配层决定。"""
    uids = [node.uid for node in nodes]
    index = {uid: position for position, uid in enumerate(uids)}
    adjacency: dict[str, list[str]] = {uid: [] for uid in uids}
    indegree = dict.fromkeys(uids, 0)
    for from_node, to_node, kind, _label, _condition in edges:
        if kind not in LAYOUT_KINDS:
            continue
        if from_node not in indegree or to_node not in indegree:
            continue
        adjacency[from_node].append(to_node)
        indegree[to_node] += 1

    depth = dict.fromkeys(uids, 0)
    ready = sorted([uid for uid in uids if indegree[uid] == 0], key=_uid_key)
    while ready:
        uid = ready.pop(0)
        for target in sorted(adjacency[uid], key=_uid_key):
            depth[target] = max(depth[target], depth[uid] + 1)
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
                ready.sort(key=_uid_key)

    positions: dict[str, tuple[float, float]] = {}
    rows: dict[int, int] = {}
    for node in sorted(nodes, key=lambda item: index.get(item.uid, 0)):
        column = depth.get(node.uid, 0)
        row = rows.get(column, 0)
        rows[column] = row + 1
        positions[node.uid] = (float(column * COLUMN_WIDTH), float(row * ROW_HEIGHT))
    return positions


# ``node_layer`` 目前只在适配层用；保留导入方便本模块与旧代码共用 clean_name 语义
__all__ = [
    "COLUMN_WIDTH",
    "EDGE_KINDS",
    "FORWARD_KINDS",
    "FRAME_TYPE_KEYS",
    "LANE_QA_SUFFIX",
    "LANE_QA_TYPE",
    "LANE_ROLE",
    "LANE_TYPE",
    "LAYOUT_KINDS",
    "MAX_NAME",
    "NON_LANE_TYPE_KEYS",
    "ROW_HEIGHT",
    "START_SPEC",
    "TAIL_SPEC",
    "Edge",
    "EdgeState",
    "NewNode",
    "NodeState",
    "PlanGraphError",
    "PlannedGraph",
    "TaskState",
    "find_cycle",
    "node_layer",
    "plan_graph",
]
