"""把编译结论导成一份可序列化的图声明（与契约包的 ``GraphSpec`` 同构）。

形状对齐 `packages/py/contracts/src/am_contracts/harness.py` 的 `GraphSpec`：

    template_key: str
    nodes: tuple[Mapping[str, Any], ...]
    edges: tuple[Mapping[str, Any], ...]
    phases: tuple[Mapping[str, Any], ...]
    definition_hash: str

这里刻意**不 import 契约包**：backend 的运行依赖还没收口到 `am_contracts`
（那是 P5 的前置），所以同构关系靠 `tests/test_graph_spec.py` 的键集合断言钉住，
契约那边加字段、这里没跟，测试就会红。

为什么需要它：运行期只要「图 + 参数」就能起跑（契约里的 ``RunSpec``），不必回库
读 `PlanNode` / `PlanEdge` 两张表。这份声明就是那个交接面。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from app.engine.plan_graph import LAYOUT_KINDS, PlannedGraph, find_cycle

# 与 am_contracts.GraphSpec 的字段一一对应；改契约必须同步这里
SPEC_KEYS = ("template_key", "nodes", "edges", "phases", "definition_hash")
NODE_KEYS = ("uid", "name", "type_key", "role_key", "x", "y")
EDGE_KEYS = ("from", "to", "kind", "label", "condition")
PHASE_KEYS = ("index", "nodes")

DEFAULT_TEMPLATE_KEY = "plan"


class GraphSpecError(ValueError):
    """导不出图声明：依赖缺失或前行边成环。"""


def content_hash(payload: Any) -> str:
    """稳定指纹：同一份图永远同一串，字段顺序不影响。"""
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def to_graph_spec(
    planned: PlannedGraph,
    *,
    template_key: str = DEFAULT_TEMPLATE_KEY,
) -> dict[str, Any]:
    """把一次编译的结论导成图声明。同一个计划重编译得到同一个 ``definition_hash``。"""
    nodes = [
        {
            "uid": node.uid,
            "name": node.name,
            "type_key": node.type_key,
            "role_key": node.role_key or "",
            "x": _position(planned, node.uid)[0],
            "y": _position(planned, node.uid)[1],
        }
        for node in planned.nodes
    ]
    edges = [
        {"from": from_node, "to": to_node, "kind": kind, "label": label, "condition": condition}
        for from_node, to_node, kind, label, condition in planned.all_edges
    ]
    if not nodes:
        raise GraphSpecError("空图导不出声明：至少要有骨架节点")

    phases = _phases(planned)
    body = {
        "template_key": template_key,
        "nodes": nodes,
        "edges": edges,
        "phases": phases,
    }
    return {**body, "definition_hash": content_hash(body)}


def _position(planned: PlannedGraph, uid: str) -> tuple[float | None, float | None]:
    position = planned.positions.get(uid)
    if position is None:
        return (None, None)
    return (position[0], position[1])


def _phases(planned: PlannedGraph) -> list[dict[str, Any]]:
    """按前行边分层：同一层可并发，层与层之间是屏障。

    只认 ``LAYOUT_KINDS``（flow / parallel / join / approve）——rework / reject 是
    回退边，算进来必然成环。
    """
    deps: dict[str, list[str]] = {node.uid: [] for node in planned.nodes}
    for from_node, to_node, kind, _label, _condition in planned.all_edges:
        if kind not in LAYOUT_KINDS:
            continue
        if from_node not in deps or to_node not in deps:
            continue
        deps[to_node].append(from_node)

    forward = [(source, target) for target, sources in deps.items() for source in sources]
    if find_cycle(forward):
        raise GraphSpecError("前行边成环，分不出层")

    waves: dict[str, int] = {}

    def wave_of(uid: str, stack: tuple[str, ...] = ()) -> int:
        if uid in waves:
            return waves[uid]
        if uid in stack:
            raise GraphSpecError(f"前行边成环：{' -> '.join([*stack, uid])}")
        sources = deps.get(uid, [])
        level = 1 if not sources else 1 + max(wave_of(source, (*stack, uid)) for source in sources)
        waves[uid] = level
        return level

    for node in planned.nodes:
        wave_of(node.uid)
    buckets: dict[int, list[str]] = {}
    for uid, level in waves.items():
        buckets.setdefault(level, []).append(uid)
    return [
        {"index": level, "nodes": sorted(uids)}
        for level, uids in sorted(buckets.items())
    ]


__all__ = [
    "DEFAULT_TEMPLATE_KEY",
    "EDGE_KEYS",
    "NODE_KEYS",
    "PHASE_KEYS",
    "SPEC_KEYS",
    "GraphSpecError",
    "content_hash",
    "to_graph_spec",
]
