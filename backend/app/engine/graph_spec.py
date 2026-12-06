"""把一份图（真相 ``plan_graphs.document``）导成可序列化的图声明。

形状对齐 `packages/py/contracts/src/am_contracts/harness.py` 的 `GraphSpec`：

    template_key: str
    nodes: tuple[Mapping[str, Any], ...]
    edges: tuple[Mapping[str, Any], ...]
    phases: tuple[Mapping[str, Any], ...]
    definition_hash: str

这里刻意**不 import 契约包**：backend 的运行依赖还没收口到 `am_contracts`
（那是 P5 的前置）。P0-4 S4 起也不再靠「测试里的键集合断言」维持两份一致——
同构的判据换成运行期：``run_spec`` 把这份 dict 交给内核前会按契约包的数据类过一遍，
契约加字段而这里没跟，装配那一刻就报错，比一条要人记着维护的断言可靠。

为什么需要它：运行期只要「图 + 参数」就能起跑（契约里的 ``RunSpec``），不必回库
读 `PlanNode` / `PlanEdge` 两张表。这份声明就是那个交接面。
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from app.engine.plan_graph import LAYOUT_KINDS, find_cycle

DEFAULT_TEMPLATE_KEY = "plan"


class GraphSpecError(ValueError):
    """导不出图声明：空图、前行边成环。"""


def content_hash(payload: Any) -> str:
    """稳定指纹：同一份图永远同一串，字段顺序不影响。"""
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def to_graph_spec(
    document: Mapping[str, Any],
    *,
    template_key: str | None = None,
) -> dict[str, Any]:
    """把一个 document 导成图声明。同一份图两次导出得到同一个 ``definition_hash``。

    入参只能是 document：Mixin/ORM/``Session`` 一律不出现（ADR-0007 判据 4）。
    """
    nodes = _nodes(document)
    if not nodes:
        raise GraphSpecError("空图导不出声明：至少要有骨架节点")
    edges = _edges(document)
    body = {
        "template_key": template_key
        or str(document.get("template_key") or DEFAULT_TEMPLATE_KEY),
        "nodes": nodes,
        "edges": edges,
        "phases": _phases(nodes, edges),
    }
    return validate_spec({**body, "definition_hash": content_hash(body)})


def validate_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    """按契约包的 ``GraphSpec`` 数据类过一遍：契约加字段/改名，导出这一刻就炸。

    这是 S4 替换「测试里的键集合断言」的那条运行期判据（ADR-0007 判据 6）：
    断言靠人记着维护，构造器不会——多了或少了字段，``GraphSpec(**spec)`` 直接 ``TypeError``。
    """
    from am_contracts.harness import GraphSpec

    try:
        GraphSpec(**spec)
    except TypeError as exc:
        raise GraphSpecError(f"图声明与契约 GraphSpec 不同构：{exc}") from exc
    return dict(spec)


def structure_hash(document: Mapping[str, Any]) -> str:
    """只覆盖「结构」（不含坐标）的指纹，``options["shape"]`` 用它判断结构是否换版。

    坐标不能算进结构指纹：用户拖一次节点就换一次版，会把「结构换版才作废旧列号」
    这条规则变成「任何拖动都作废」，画布会自己跳。
    """
    body = {
        "template_key": str(document.get("template_key") or DEFAULT_TEMPLATE_KEY),
        "nodes": [
            {key: value for key, value in node.items() if key not in {"x", "y"}}
            for node in _nodes(document)
        ],
        "edges": _edges(document),
    }
    return content_hash(body)


def _nodes(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    layout = dict(document.get("layout") or {})
    nodes: list[dict[str, Any]] = []
    for node in document.get("nodes") or []:
        uid = str(node.get("uid") or "")
        point = layout.get(uid) or [None, None]
        nodes.append(
            {
                "uid": uid,
                "name": str(node.get("name") or ""),
                "type_key": str(node.get("type_key") or ""),
                "role_key": str(node.get("role_key") or ""),
                # 状态声明随 spec 一起导出（P0-3）：harness 与校验器都从 spec 读，不另查库。
                "reads": [str(item) for item in (node.get("reads") or [])],
                "writes": [str(item) for item in (node.get("writes") or [])],
                "routes": [str(item) for item in (node.get("routes") or [])],
                "x": point[0],
                "y": point[1],
            }
        )
    return nodes


def _edges(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "from": str(edge.get("from") or ""),
            "to": str(edge.get("to") or ""),
            "kind": str(edge.get("kind") or "flow"),
            "label": str(edge.get("label") or ""),
            "condition": str(edge.get("condition") or ""),
        }
        for edge in document.get("edges") or []
    ]


def _phases(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按前行边分层：同一层可并发，层与层之间是屏障。

    只认 ``LAYOUT_KINDS``（flow / parallel / join / approve）——rework / reject 是
    回退边，算进来必然成环。
    """
    uids = [node["uid"] for node in nodes]
    deps: dict[str, list[str]] = {uid: [] for uid in uids}
    for edge in edges:
        if edge["kind"] not in LAYOUT_KINDS:
            continue
        if edge["from"] not in deps or edge["to"] not in deps:
            continue
        deps[edge["to"]].append(edge["from"])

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

    for uid in uids:
        wave_of(uid)
    buckets: dict[int, list[str]] = {}
    for uid, level in waves.items():
        buckets.setdefault(level, []).append(uid)
    return [
        {"index": level, "nodes": sorted(bucket)}
        for level, bucket in sorted(buckets.items())
    ]


__all__ = [
    "DEFAULT_TEMPLATE_KEY",
    "GraphSpecError",
    "content_hash",
    "structure_hash",
    "to_graph_spec",
    "validate_spec",
]
