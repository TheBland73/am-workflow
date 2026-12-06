"""图的唯一真相：一份规范化 document，两处派生物（P0-4 / `docs/adr/0007-图的唯一真相.md`）。

真相是 ``plan_graphs.document``（本模块负责读写它）。派生物有两个：

- ``plan_nodes`` / ``plan_edges`` —— **物化投影**，由 :func:`to_rows` 从 document 重建，
  供查询、统计、画布渲染用；除本模块之外谁都不许写它们。
- ``graph_spec`` —— **Run 快照的序列化格式**，由 document 生成（见
  ``graph_spec.to_graph_spec``），不再回库读表。

写入口只有一个：:func:`save_document`。读真相走 :func:`load_document`（老计划首读时用
投影现算一份 document 落表，幂等迁移）。读投影继续走 ``PlanNode`` / ``PlanEdge``。

开关 ``GRAPH_DOC=doc|rows``：缺省 ``doc``（document 是真相、写它顺带物化投影）；
``rows`` 是回滚位（两表仍是真相，document 只做只读镜像，不物化）。缺省值之外一律报错——
真相的来源是契约，不是可以随便加第三种的东西。
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Plan, PlanEdge, PlanGraph, PlanNode

GRAPH_DOC_VERSION = 1
MODE_ENV = "GRAPH_DOC"
MODE_DOC = "doc"
MODE_ROWS = "rows"
MODES = (MODE_DOC, MODE_ROWS)

NODE_FIELDS = (
    "uid",
    "name",
    "type_key",
    "role_key",
    "description",
    "order_index",
    # 实例级状态声明（P0-3）：留空 = 跟随类型级声明。收进白名单，否则规范化会静默丢字段。
    "reads",
    "writes",
    "routes",
)

EDGE_FIELDS = ("from", "to", "kind", "label", "condition", "managed", "order_index")

# 前行边：参与分层，必须无环。rework / reject 是回退边，天生成环。
FORWARD_KINDS = frozenset({"flow", "parallel", "join", "approve"})
EDGE_KINDS = FORWARD_KINDS | {"rework", "reject"}


class GraphDocError(ValueError):
    """document 不合法：引用断裂、uid 重复、前行边成环、模式选错。"""


def mode(config: Mapping[str, str] | None = None) -> str:
    """读当前真相来源（``doc`` / ``rows``）。给测试一个显式的 config 隔离 env。"""
    source = os.environ if config is None else config
    value = str(source.get(MODE_ENV) or MODE_DOC).strip().lower()
    if value not in MODES:
        raise GraphDocError(
            f"{MODE_ENV}={value!r} 不是已注册的图真相模式；可用：{list(MODES)}。"
            " 真相只有一个来源：选不出来就报错，不回落。"
        )
    return value


def empty_document(template_key: str = "") -> dict[str, Any]:
    return {
        "version": GRAPH_DOC_VERSION,
        "template_key": template_key,
        "options": {},
        "nodes": [],
        "edges": [],
        "layout": {},
    }


def normalize(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """把任何来源的 document 收敛成规范形状：字段齐、有排序、可稳定指纹。"""
    raw = dict(document or {})
    nodes = [
        _node_row(item) for item in (raw.get("nodes") or []) if isinstance(item, Mapping)
    ]
    edges = [
        _edge_row(item) for item in (raw.get("edges") or []) if isinstance(item, Mapping)
    ]
    nodes.sort(key=lambda node: (int(node["order_index"]), str(node["uid"])))
    edges.sort(key=lambda edge: (int(edge["order_index"]), str(edge["from"]), str(edge["to"])))
    layout = {
        str(uid): [float(point[0]), float(point[1])]
        for uid, point in sorted((raw.get("layout") or {}).items())
        if isinstance(point, (list, tuple)) and len(point) == 2
    }
    return {
        "version": GRAPH_DOC_VERSION,
        "template_key": str(raw.get("template_key") or ""),
        "options": {str(key): value for key, value in (raw.get("options") or {}).items()},
        "nodes": nodes,
        "edges": edges,
        "layout": layout,
    }


def _node_row(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "uid": str(item.get("uid") or ""),
        "name": str(item.get("name") or ""),
        "type_key": str(item.get("type_key") or "agent.task"),
        "role_key": str(item.get("role_key") or ""),
        "description": str(item.get("description") or ""),
        "order_index": int(item.get("order_index") or 0),
        "reads": _key_list(item.get("reads")),
        "writes": _key_list(item.get("writes")),
        "routes": _key_list(item.get("routes")),
    }


def _key_list(value: Any) -> list[str]:
    """状态声明归一化：只收字符串、去空、去重、保序（形状校验在注册表里做）。"""
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for raw in value:
        key = str(raw or "").strip()
        if key and key not in out:
            out.append(key)
    return out


def _edge_row(item: Mapping[str, Any]) -> dict[str, Any]:
    managed = item.get("managed")
    return {
        "from": str(item.get("from") or ""),
        "to": str(item.get("to") or ""),
        "kind": str(item.get("kind") or "flow"),
        "label": str(item.get("label") or ""),
        "condition": str(item.get("condition") or ""),
        "managed": None if managed is None else bool(managed),
        "order_index": int(item.get("order_index") or 0),
    }


def validate(document: Mapping[str, Any]) -> None:
    """document 的结构判据。只查「图能不能成立」，不查业务语义。"""
    nodes = list(document.get("nodes") or [])
    edges = list(document.get("edges") or [])
    uids: list[str] = []
    for node in nodes:
        uid = str(node.get("uid") or "")
        if not uid:
            raise GraphDocError("节点缺少 uid")
        if uid in uids:
            raise GraphDocError(f"uid 重复：{uid}")
        uids.append(uid)
    known = set(uids)
    forward: list[tuple[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in edges:
        source, target = str(edge.get("from") or ""), str(edge.get("to") or "")
        kind = str(edge.get("kind") or "flow")
        if kind not in EDGE_KINDS:
            raise GraphDocError(f"未知的边类型：{kind}")
        if source not in known or target not in known:
            raise GraphDocError(f"边引用了不存在的节点：{source} -> {target}")
        if source == target:
            raise GraphDocError(f"自环：{source}")
        key = (source, target, kind)
        if key in seen:
            # 投影表按 (from, to, kind) 对齐，重复边会让「真相与投影一致」永远不成立
            raise GraphDocError(f"重复的边：{source} -> {target}（{kind}）")
        seen.add(key)
        if kind in FORWARD_KINDS:
            forward.append((source, target))
    cycle = _find_cycle(forward)
    if cycle:
        raise GraphDocError(f"前行边成环：{' -> '.join(cycle)}")


def _find_cycle(pairs: list[tuple[str, str]]) -> list[str] | None:
    """迭代式 DFS 找环，返回环上的节点链（首尾相同），没有环返回 None。

    与 ``app.engine.plan_graph.find_cycle`` 同算法。这里刻意留一份副本而不是 import：
    ``app.graph`` 是比 ``engine`` 更低的持久化层，S3 之后 ``engine`` 要反过来 import 本包，
    从下面往上引会把两个包锁成循环。两处合并的时机是 P1-3（``engine`` 收口时）。
    """
    adjacency: dict[str, list[str]] = {}
    for from_node, to_node in pairs:
        adjacency.setdefault(from_node, []).append(to_node)
        adjacency.setdefault(to_node, [])
    color: dict[str, int] = {}
    path: list[str] = []
    for root in sorted(adjacency):
        if color.get(root, 0):
            continue
        color[root] = 1
        path.append(root)
        stack: list[tuple[str, Any]] = [(root, iter(sorted(adjacency[root])))]
        while stack:
            node, children = stack[-1]
            descended = False
            for child in children:
                state = color.get(child, 0)
                if state == 0:
                    color[child] = 1
                    path.append(child)
                    stack.append((child, iter(sorted(adjacency[child]))))
                    descended = True
                    break
                if state == 1:
                    return [*path[path.index(child) :], child]
            if not descended:
                color[node] = 2
                path.pop()
                stack.pop()
    return None


def fingerprint(document: Mapping[str, Any]) -> str:
    """稳定指纹：同一张图永远同一串，字段顺序与空白不影响。"""
    payload = normalize(document)
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def from_rows(session: Session, plan: Plan) -> dict[str, Any]:
    """从两张投影表现算一份 document（老库迁移、以及 ``rows`` 模式的对账都走它）。"""
    nodes = (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan.id)
        .order_by(PlanNode.order_index, PlanNode.id)
        .all()
    )
    edges = (
        session.query(PlanEdge)
        .filter(PlanEdge.plan_id == plan.id)
        .order_by(PlanEdge.order_index, PlanEdge.id)
        .all()
    )
    document = empty_document(str((plan.graph_json or {}).get("template_key") or ""))
    document["options"] = dict(plan.graph_json or {})
    document["nodes"] = [
        {
            "uid": node.node_uid,
            "name": node.name or "",
            "type_key": node.type_key or "agent.task",
            "role_key": node.role_key or "",
            "description": node.description or "",
            "order_index": int(node.order_index or 0),
            "reads": list(node.reads_json or []),
            "writes": list(node.writes_json or []),
            "routes": list(node.routes_json or []),
        }
        for node in nodes
    ]
    document["edges"] = [
        {
            "from": edge.from_node,
            "to": edge.to_node,
            "kind": edge.kind or "flow",
            "label": edge.label or "",
            "condition": edge.condition or "",
            "managed": edge.managed,
            "order_index": int(edge.order_index or 0),
        }
        for edge in edges
    ]
    document["layout"] = {
        node.node_uid: [float(node.x), float(node.y)]
        for node in nodes
        if node.x is not None and node.y is not None
    }
    return normalize(document)


def to_rows(session: Session, plan_id: str, document: Mapping[str, Any]) -> None:
    """把 document 物化成两张投影表：对齐到「一行不多、一行不少」，且不换行的身份。

    只许 :func:`save_document` 调它。语义是**对齐**而不是「全删再插」：``plan_nodes.id``
    与 ``created_at`` 是别人看得见的事实（画布顺序、审计时间），整表重建会把它们撞掉，
    还会让 SQLite 复用主键、在 identity map 里打架。对齐之后仍然满足「投影 = 真相」：
    真相里没有的行会被删掉，字段一律按真相重写。
    """
    doc = normalize(document)

    nodes = {
        row.node_uid: row
        for row in session.query(PlanNode).filter(PlanNode.plan_id == plan_id).all()
    }
    keep: set[str] = set()
    for item in doc["nodes"]:
        uid = item["uid"]
        point = doc["layout"].get(uid)
        row = nodes.get(uid)
        if row is None:
            row = PlanNode(plan_id=plan_id, node_uid=uid)
            session.add(row)
        row.name = item["name"]
        row.type_key = item["type_key"]
        row.role_key = item["role_key"] or None
        row.description = item["description"]
        row.order_index = item["order_index"]
        row.reads_json = list(item.get("reads") or [])
        row.writes_json = list(item.get("writes") or [])
        row.routes_json = list(item.get("routes") or [])
        row.x = None if point is None else point[0]
        row.y = None if point is None else point[1]
        keep.add(uid)
    dropped = [uid for uid in nodes if uid not in keep]
    if dropped:
        session.query(PlanNode).filter(
            PlanNode.plan_id == plan_id, PlanNode.node_uid.in_(dropped)
        ).delete(synchronize_session="fetch")

    edges = {
        (row.from_node, row.to_node, row.kind): row
        for row in session.query(PlanEdge).filter(PlanEdge.plan_id == plan_id).all()
    }
    kept: set[tuple[str, str, str]] = set()
    for item in doc["edges"]:
        key = (item["from"], item["to"], item["kind"])
        row = edges.get(key)
        if row is None:
            row = PlanEdge(
                plan_id=plan_id, from_node=key[0], to_node=key[1], kind=key[2]
            )
            session.add(row)
        row.label = item["label"]
        row.condition = item["condition"]
        row.managed = item["managed"]
        row.order_index = item["order_index"]
        kept.add(key)
    for key, row in edges.items():
        if key in kept:
            continue
        session.delete(row)
    session.flush()


def load_document(session: Session, plan: Plan) -> dict[str, Any]:
    """读真相。老计划第一次读时用投影现算一份落表（幂等），此后只读那一份。"""
    row = session.get(PlanGraph, plan.id)
    if row is not None and row.document:
        return normalize(row.document)
    document = from_rows(session, plan)
    save_document(session, plan, document)
    return document


def save_document(
    session: Session, plan: Plan, document: Mapping[str, Any]
) -> dict[str, Any]:
    """唯一写入口：校验 → 指纹 → 落真相 →（``doc`` 模式）物化投影。

    返回 ``{"document": …, "fingerprint": …}``。``rows`` 模式下不物化：那时两表才是真相，
    document 只是对账镜像。
    """
    doc = normalize(document)
    validate(doc)
    digest = fingerprint(doc)
    row = session.get(PlanGraph, plan.id)
    if row is None:
        row = PlanGraph(plan_id=plan.id, document=doc, fingerprint=digest)
        session.add(row)
    else:
        row.document = doc
        row.fingerprint = digest
    if mode() == MODE_DOC:
        to_rows(session, plan.id, doc)
    session.flush()
    return {"document": doc, "fingerprint": digest}


def mutate_document(
    session: Session, plan: Plan, change: Callable[[dict[str, Any]], None]
) -> dict[str, Any]:
    """对真相做一次修改：读 → 改 → 校验 → 写。**所有业务写点都从这里进。**

    为什么不是「各自 load 再 save」：那样每个写点都要记得改完回写，漏一次就出现
    「行表变了、真相没变」的最坏漂移。这里把三件事绑成一次调用，`change` 只负责改字典。
    """
    document = load_document(session, plan)
    change(document)
    return save_document(session, plan, document)


__all__ = [
    "EDGE_FIELDS",
    "EDGE_KINDS",
    "FORWARD_KINDS",
    "GRAPH_DOC_VERSION",
    "MODES",
    "MODE_DOC",
    "MODE_ENV",
    "MODE_ROWS",
    "NODE_FIELDS",
    "GraphDocError",
    "empty_document",
    "fingerprint",
    "from_rows",
    "load_document",
    "mode",
    "mutate_document",
    "normalize",
    "save_document",
    "to_rows",
    "validate",
]
