"""计划图的纯计算层：给定节点与任务，算出该有的节点、边与坐标，不碰数据库。

这一层没有 session、没有模型调用、没有随机，同一份输入永远得到同一份输出——
所以它能脱离数据库单测（``backend/tests/test_plan_graph.py`` 就是纯数据驱动），
也是以后把图编译交给 ``GraphSpec`` 的落点。

调用关系：``plan_compile.compile_plan()`` 负责读库、调这里算、再把结果写回库。

一条硬规矩：**图里每个节点都必须是「从节点类型里挑出来的」**。节点的身份由
``type_key`` 决定，标题就是类型名（开发 / 校验 / 复核 / 验收门 / 开始 / 结束），
任务只是挂在节点下的负载。所以这里不再按「设计章节」造节点，也不再有只为好看而存
在的汇聚节点——节点数与边数都必须能在运行期一一对上。

编排形状（唯一一种，N = 开发节点数）：

    Start ─并行→ Dev_1..N ─交付→ QA ─校验→ Guard ─裁决→ Gate ─通过→ End
                  ↑                  │                     │
                  └──── 返工 ────────┘                     └── 驳回 ─→ QA

边数恒为 ``3N + 4``：并行 N、交付 N、返工 N、校验 1、裁决 1、通过 1、驳回 1。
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

# 四个业务类型 + 两个端点：节点类型就是节点身份，标题取这里的类型名
DEV_TYPE = "exec.dev"
DEV_NAME = "开发"
STAGE_TYPE = "judge.sqa"
STAGE_NAME = "校验"
GUARD_TYPE = "judge.senior"
GUARD_NAME = "复核"
GATE_TYPE = "human.gate"
GATE_NAME = "验收门"
START_SPEC = ("entry.start", "开始")
END_SPEC = ("entry.end", "结束")
STAGE_SPEC = (STAGE_TYPE, STAGE_NAME)
GUARD_SPEC = (GUARD_TYPE, GUARD_NAME)
GATE_SPEC = (GATE_TYPE, GATE_NAME)
#: 开发节点怎么分组：``type`` 一类型一节点（默认，任务全挂一个开发节点），
#: ``section`` 按设计章节拆成多条并行车道。
GROUP_BY = ("type", "section")
#: 骨架节点：这些类型全图各一个；其余类型都是挂在骨架上的业务节点
FRAME_TYPE_KEYS = frozenset(
    [START_SPEC[0], STAGE_TYPE, GUARD_TYPE, GATE_TYPE, END_SPEC[0]]
)
# 兼容旧名（compile 与旧调用方还在引）
NON_LANE_TYPE_KEYS = FRAME_TYPE_KEYS
LANE_TYPE = DEV_TYPE
LANE_ROLE = "dev_implementer"
LANE_QA_TYPE = STAGE_TYPE
LANE_QA_SUFFIX = "· QA Gate"
MAX_NAME = 60

# 画布网格：列宽 220，行高 96，前端按这个比例画连线
COLUMN_WIDTH = 220
ROW_HEIGHT = 96

# 旧的自动生成节点名：重编译时按这些特征识别并退休（用户自己起的名字不在此列）
_LEGACY_NAMES = frozenset(
    {"Start", "End", "Merge", "Spec Integrity Guard", "Acceptance Gate"}
)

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
    #: 结构重排后不再属于这张图的旧节点（编译时若空则删）
    retire: list[str] = field(default_factory=list)
    #: 规范名：把「模块划分（ui 行）」这类旧标题改回类型名
    renames: dict[str, str] = field(default_factory=dict)
    #: 本图真正的业务节点（开发/校验/复核/验收门的 uid）——运行期按它建运行节点
    stages: list[str] = field(default_factory=list)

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
    group_by: str = "type",
) -> PlannedGraph:
    """按「开始 → 开发 → 校验 → 复核 → 验收 → 结束」装配整张图。

    只补不改：已有节点一律复用，用户的坐标不动，手加的边全部保留；
    只有结构重排后确实不属于本图的旧骨架节点会被列进 ``retire``。
    """
    if group_by not in GROUP_BY:
        raise PlanGraphError(f"unsupported group_by: {group_by}")
    existing_edges = list(edges or [])
    builder = _Builder(list(nodes))
    start = builder.frame(*START_SPEC)
    devs = builder.devs(tasks, group_by)
    stage = builder.frame(*STAGE_SPEC)
    guard = builder.frame(*GUARD_SPEC)
    gate = builder.frame(*GATE_SPEC)
    end = builder.frame(*END_SPEC)

    managed = _shape(
        start.uid, [dev.uid for dev in devs], stage.uid, guard.uid, gate.uid, end.uid
    )
    managed_keys = {(a, b, kind) for a, b, kind, _label, _cond in managed}
    manual = [
        edge
        for edge in existing_edges
        if (edge.from_node, edge.to_node, edge.kind) not in managed_keys
    ]

    # 校验放在写库之前：适配层拿到异常就回滚，不会留半张图
    _validate_edges([*managed, *(edge.as_tuple() for edge in manual)])

    keep = {start.uid, stage.uid, guard.uid, gate.uid, end.uid, *(dev.uid for dev in devs)}
    planned = PlannedGraph(
        nodes=builder.all_nodes(),
        new_nodes=builder.created,
        managed=managed,
        manual=manual,
        assignments=builder.assignments,
        lanes=[dev.uid for dev in devs],
        retire=_retire(builder.nodes, keep, _sections(tasks)),
        renames=builder.renames,
        stages=[*(dev.uid for dev in devs), stage.uid, guard.uid, gate.uid],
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
        self.renames: dict[str, str] = {}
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

    def add(self, *, name: str, type_key: str, role_key: str | None = None) -> NodeState:
        uid = self._next_uid()
        node = NodeState(uid=uid, type_key=type_key, name=name, role_key=role_key)
        self.nodes.append(node)
        self.created.append(NewNode(uid=uid, name=name, type_key=type_key, role_key=role_key))
        return node

    def frame(self, type_key: str, name: str) -> NodeState:
        """骨架节点按类型复用：同类节点只认第一个，标题改回类型名。"""
        for node in self.nodes:
            if node.type_key == type_key:
                self._want_name(node, name)
                return node
        return self.add(name=name, type_key=type_key)

    def _want_name(self, node: NodeState, name: str) -> None:
        """骨架节点：旧图里的英文名改回类型名（用户自己起过的名字不动）。"""
        current = clean_name(node.name, "")
        if current == name:
            return
        if not current or current in _LEGACY_NAMES or current.endswith(LANE_QA_SUFFIX):
            self.renames[node.uid] = name

    def _want_dev_name(self, node: NodeState, name: str) -> None:
        """开发节点：任何「按章节命名」的旧标题都改回类型名。"""
        current = clean_name(node.name, "")
        if current != name and not current.startswith(DEV_NAME):
            self.renames[node.uid] = name

    def all_nodes(self) -> list[NodeState]:
        return list(self.nodes)

    # -- 开发节点 --------------------------------------------------
    def devs(self, tasks: list[TaskState], group_by: str) -> list[NodeState]:
        """按分组粒度造开发节点：一类型一节点，或一设计章节一条并行车道。"""
        frame_uids = {node.uid for node in self.nodes if node.type_key in FRAME_TYPE_KEYS}
        by_uid = {node.uid: node for node in self.nodes}
        candidates = [
            node for node in self.nodes if node.type_key == DEV_TYPE and node.uid not in frame_uids
        ]
        bound: dict[str, list[TaskState]] = OrderedDict()
        for task in tasks:
            uid = task.node_uid or ""
            if uid and uid in by_uid and by_uid[uid].type_key == DEV_TYPE:
                bound.setdefault(uid, []).append(task)

        groups = _groups(tasks, group_by)
        used: set[str] = set()
        devs: list[NodeState] = []
        for key, members in groups.items():
            node = self._pick_dev(key, members, candidates, bound, used, group_by, len(groups))
            used.add(node.uid)
            if node not in devs:
                devs.append(node)
            for task in members:
                if task.node_uid != node.uid:
                    self.assignments[task.index] = node.uid
        if not groups:
            # 没有任务也要有一个开发节点：图的结构不能因为空计划而缺一段
            node = self._pick_dev("", [], candidates, bound, used, "type", 1)
            devs.append(node)
        return devs

    def _pick_dev(
        self,
        key: str,
        members: list[TaskState],
        candidates: list[NodeState],
        bound: dict[str, list[TaskState]],
        used: set[str],
        group_by: str,
        total: int,
    ) -> NodeState:
        name = _dev_name(key, total)
        # 1) 任务已经绑在这个类型节点上：直接复用，并统一标题
        for task in members:
            node = next((c for c in candidates if c.uid == task.node_uid), None)
            if node is not None:
                self._want_dev_name(node, name)
                return node
        # 2) 同期同名节点（重编译时不会越编越多）
        for node in candidates:
            if node.uid in used:
                continue
            if clean_name(node.name, "") == name:
                return node
        # 3) 一类型一节点：剩下的单个空类型节点直接接管
        if group_by == "type":
            for node in candidates:
                if node.uid not in used and not bound.get(node.uid):
                    self._want_dev_name(node, name)
                    return node
        return self.add(name=name, type_key=DEV_TYPE, role_key=_type_role(DEV_TYPE))


def _groups(tasks: list[TaskState], group_by: str) -> "OrderedDict[str, list[TaskState]]":
    """按粒度分组：``type`` 全并一组，``section`` 一章一组（保持文档顺序）。"""
    groups: OrderedDict[str, list[TaskState]] = OrderedDict()
    if group_by == "type":
        if tasks:
            groups[""] = list(tasks)
        return groups
    for task in tasks:
        groups.setdefault(clean_name(task.design_section, ""), []).append(task)
    return groups


def _dev_name(section: str, total: int) -> str:
    """只有一个开发节点时标题就是类型名；拆成多条车道时带上章节。"""
    if total <= 1 or not section:
        return DEV_NAME
    return f"{DEV_NAME} · {section}"[:MAX_NAME].strip()


def _type_role(type_key: str) -> str | None:
    # 角色目录里没有 dev_implementer，落回 exec.dev 的默认角色 dev，保证流程能解析角色
    spec = role_catalog.get_role(LANE_ROLE)
    if spec is not None:
        return spec.role_key
    return role_catalog.role_for_type_key(type_key)


def _sections(tasks: list[TaskState]) -> set[str]:
    """设计章节名集合：上一版编译器拿它当节点标题，正是旧车道节点的指纹。"""
    return {clean_name(task.design_section, "") for task in tasks if clean_name(task.design_section, "")}


def _retire(nodes: list[NodeState], keep: set[str], sections: set[str]) -> list[str]:
    """重编译时退休旧骨架：上一版按章节造的 QA 门、Merge 汇聚点、旧车道节点。

    「旧车道节点」认两种指纹：标题以「开发 · 」开头，或标题恰好等于某个设计章节名
    （上一版编译器直接拿章节文本当节点名）。用户自己起名的节点两条都不沾，不会被退回。
    """
    retired: list[str] = []
    for node in nodes:
        if node.uid in keep:
            continue
        name = clean_name(node.name, "")
        legacy = (
            node.type_key == STAGE_TYPE
            or node.type_key == "control.merger"
            or name in _LEGACY_NAMES
            or name.endswith(LANE_QA_SUFFIX)
            or name.startswith(f"{DEV_NAME} · ")
            or name in sections
        )
        if legacy:
            retired.append(node.uid)
    return retired


def _shape(
    start: str,
    devs: list[str],
    stage: str,
    guard: str,
    gate: str,
    end: str,
) -> list[Edge]:
    """唯一一种编排形状；每条边都有运行期含义，没有装饰边。"""
    shape: list[Edge] = []
    for dev in devs:
        shape.append((start, dev, "parallel", "并行", ""))
    for dev in devs:
        shape.append((dev, stage, "flow", "交付", ""))
    shape.append((stage, guard, "flow", "校验", ""))
    shape.append((guard, gate, "flow", "裁决", ""))
    shape.append((gate, end, "approve", "通过", "gate == approved"))
    shape.append((gate, stage, "reject", "驳回", "gate == rejected"))
    for dev in devs:
        shape.append((stage, dev, "rework", "返工", "verdict == block"))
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
    "DEV_NAME",
    "DEV_TYPE",
    "EDGE_KINDS",
    "FORWARD_KINDS",
    "FRAME_TYPE_KEYS",
    "GATE_SPEC",
    "GATE_TYPE",
    "GROUP_BY",
    "GUARD_SPEC",
    "GUARD_TYPE",
    "LANE_QA_SUFFIX",
    "LANE_QA_TYPE",
    "LANE_ROLE",
    "LANE_TYPE",
    "LAYOUT_KINDS",
    "MAX_NAME",
    "NON_LANE_TYPE_KEYS",
    "ROW_HEIGHT",
    "START_SPEC",
    "STAGE_SPEC",
    "STAGE_TYPE",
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
