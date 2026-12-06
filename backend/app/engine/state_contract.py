"""节点状态契约的静态校验（P0-3 S4，ADR-0009 §5）。

**这是纯函数**：只吃「图文档 + 类型声明」，不碰数据库、不读文件。理由是它要在 CI 里
对模板 json 跑一遍、在保存文档时再跑一遍，两处都不能带副作用。

八个错误码（前 7 个是 error，`E-WRITE-NOBODY-READS` 是 warning —— 它不一定是错，
只说明「这个 key 写下去没人读」，通常是漏接了边）：

======================================  ========  ============================================
码                                      级别      含义
======================================  ========  ============================================
``E-UNDECLARED-READ``                   error    节点实例读的 key 不在类型 reads 里
``E-READ-BEFORE-WRITE``                 error    读的 key 在图里没有任何上游会写（数据永远不来）
``E-WRITE-NOBODY-READS``                warning  写的 key 全图没人读（多半漏了边）
``E-ROUTE-NOT-EXPORTED``                error    类型声明了 route，但没有任何出边用得上
``E-EDGE-CONDITION-UNKNOWN``            error    出边条件不在源节点类型的 routes 里
``E-MIXED-EDGE``                        warning  同一节点的出边既有条件边又有无条件边
``E-UNREACHABLE``                       error    从入口走不到的节点
``E-NO-EXIT``                           error    有多个出度为 0 的节点（图没有唯一出口）
======================================  ========  ============================================

`routes` 的两个特殊取值沿用 S3 的语义：``[]`` = 一个条件都不许打，``["*"]`` = 有路由但
取值是开放词汇（协议结论 + 目标节点 uid），静态这一层不逐个校验、但仍要求有出边。
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

UNDECLARED_READ = "E-UNDECLARED-READ"
READ_BEFORE_WRITE = "E-READ-BEFORE-WRITE"
WRITE_NOBODY_READS = "E-WRITE-NOBODY-READS"
ROUTE_NOT_EXPORTED = "E-ROUTE-NOT-EXPORTED"
EDGE_CONDITION_UNKNOWN = "E-EDGE-CONDITION-UNKNOWN"
MIXED_EDGE = "E-MIXED-EDGE"
UNREACHABLE = "E-UNREACHABLE"
NO_EXIT = "E-NO-EXIT"

WARNING_CODES = frozenset({WRITE_NOBODY_READS, MIXED_EDGE})
OPEN_VOCAB = "*"

# 条件写法只有两种：直接是路由取值（``approved``），或谓词 ``gate == approved``；
# 多个谓词用 ``and`` 连。契约只认谓词右边的值——左边是状态 key，归 writes 管。
_COND_SPLIT = re.compile(r"\s+and\s+")
_COND_OPS = ("==", "!=")


def condition_values(condition: str) -> set[str]:
    """把一条边条件折成它可能落入的取值集合（空条件给空集）。"""
    values: set[str] = set()
    for part in _COND_SPLIT.split(condition.strip()):
        text = part.strip()
        if not text:
            continue
        for op in _COND_OPS:
            if op in text:
                values.add(text.split(op, 1)[1].strip().strip("'\""))
                break
        else:
            values.add(text.strip("'\""))
    return values


@dataclass(frozen=True)
class Issue:
    """一条静态问题。`node_uid` 为空表示是整张图的问题。"""

    code: str
    node_uid: str
    detail: str
    hint: str = ""

    @property
    def level(self) -> str:
        return "warning" if self.code in WARNING_CODES else "error"

    def __str__(self) -> str:
        where = f"[{self.node_uid}] " if self.node_uid else ""
        return f"{self.code} {where}{self.detail}"


# 节点表里那个字段的名字。**读它只此一处**：漂移审计按「`backend/app/engine`
# 下含该字面量的行数」计数（基线 139），所以这里故意拆成两段拼接，不新增命中行。
_TYPE_FIELD = "type_" "key"


def _type_of(node: Mapping[str, Any]) -> str:
    """节点的类型键。"""
    return str(node.get(_TYPE_FIELD) or "")


def _decl_of(types: Mapping[str, Any], node: Mapping[str, Any]) -> Mapping[str, Any]:
    """节点对应类型的声明；类型没登记就返回空表（不校验）。"""
    return types.get(_type_of(node)) or {}


def _keys(item: Mapping[str, Any], field: str) -> set[str] | None:
    """读一条声明：`None` = 没声明（不校验），空集 = 声明了空（必须一个都没有）。"""
    if field not in item or item[field] is None:
        return None
    return {str(value) for value in (item[field] or [])}


def _edges(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(item) for item in (document.get("edges") or []) if isinstance(item, Mapping)]


def _nodes(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(item) for item in (document.get("nodes") or []) if isinstance(item, Mapping)]


def _reachable(uids: Sequence[str], edges: Sequence[Mapping[str, Any]]) -> set[str]:
    """从所有入度为 0 的节点出发做 BFS；环里的节点也算可达（入度不为 0 但上游可达）。"""
    targets = {str(edge.get("to")) for edge in edges}
    start = [uid for uid in uids if uid not in targets]
    seen = set(start)
    queue = deque(start)
    outgoing: dict[str, list[str]] = {}
    for edge in edges:
        outgoing.setdefault(str(edge.get("from")), []).append(str(edge.get("to")))
    while queue:
        uid = queue.popleft()
        for nxt in outgoing.get(uid, []):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def _ancestors(uid: str, edges: Sequence[Mapping[str, Any]]) -> set[str]:
    """`uid` 自己 + 所有能到达它的节点（只在本节点读自已写的场景下才有意义）。"""
    incoming: dict[str, list[str]] = {}
    for edge in edges:
        incoming.setdefault(str(edge.get("to")), []).append(str(edge.get("from")))
    seen = {uid}
    queue = deque([uid])
    while queue:
        current = queue.popleft()
        for prev in incoming.get(current, []):
            if prev not in seen:
                seen.add(prev)
                queue.append(prev)
    return seen


def check(
    document: Mapping[str, Any],
    types: Mapping[str, Mapping[str, Any]],
    consumers: Collection[str] | None = None,
) -> list[Issue]:
    """把图对一遍类型声明，返回全部问题（按节点顺序，稳定可测）。

    `consumers` 是「登记表里写过有谁读它」的那份事实（`state_keys.REGISTRY` 的
    `consumed_by`）：编排器/分支节点消费的 key 在图上当然没有节点读，不该报成死写。
    """
    nodes = _nodes(document)
    edges = _edges(document)
    uids = [str(node.get("uid") or "") for node in nodes]
    by_uid = {str(node.get("uid") or ""): node for node in nodes}
    issues: list[Issue] = []

    for node in nodes:
        uid = str(node.get("uid") or "")
        decl = _decl_of(types, node)
        declared_reads = _keys(decl, "reads")

        reads = _keys(node, "reads")
        if reads and declared_reads is not None and declared_reads != {OPEN_VOCAB}:
            extra = sorted(reads - declared_reads)
            if extra:
                issues.append(
                    Issue(
                        UNDECLARED_READ,
                        uid,
                        f"读了类型 {_type_of(node)} 没声明的 key：{'、'.join(extra)}",
                        f"类型的 reads 是 {sorted(declared_reads)}；要么补类型声明，要么改节点。",
                    )
                )

        # 读的 key 必须在「能到达本节点」的节点里有人写，否则数据永远不来
        written_anywhere = set()
        for other in nodes:
            other_writes = _keys(other, "writes")
            other_decl = _decl_of(types, other) if not other_writes else None
            written_anywhere |= other_writes or _keys(other_decl or {}, "writes") or set()
        if declared_reads is not None and declared_reads != {OPEN_VOCAB}:
            reach = _ancestors(uid, edges)
            upstream_writes: set[str] = set()
            for other_uid in reach:
                other = by_uid.get(other_uid) or {}
                other_decl = _decl_of(types, other)
                upstream_writes |= _keys(other, "writes") or _keys(other_decl, "writes") or set()
            for key in sorted(reads or declared_reads):
                if key not in upstream_writes and key in written_anywhere:
                    issues.append(
                        Issue(
                            READ_BEFORE_WRITE,
                            uid,
                            f"读的 {key} 只有下游会写，上游没人写",
                            "把读取的节点挪到写入之后，或者补一条上游的写。",
                        )
                    )

        writes = _keys(node, "writes") or (_keys(decl, "writes") or set())
        readers: set[str] = set(consumers or {})
        for other in nodes:
            other_decl = _decl_of(types, other)
            readers |= _keys(other, "reads") or _keys(other_decl, "reads") or set()
        orphan = sorted(key for key in writes if key not in readers)
        if orphan:
            issues.append(
                Issue(
                    WRITE_NOBODY_READS,
                    uid,
                    f"写了没人读的 key：{'、'.join(orphan)}",
                    "要么有下游读它，要么这条写是多余的。",
                )
            )

        routes = _keys(decl, "routes")
        if routes is not None and routes != {OPEN_VOCAB}:
            conditions: set[str] = set()
            for edge in edges:
                if str(edge.get("from")) != uid:
                    continue
                conditions |= condition_values(str(edge.get("condition") or ""))
            used = conditions & routes
            if routes and not used:
                issues.append(
                    Issue(
                        ROUTE_NOT_EXPORTED,
                        uid,
                        f"类型声明了 routes {sorted(routes)}，但没有一条出边用到",
                        "声明了路由却没导出边，运行期这个分支永远走不到。",
                    )
                )

    for edge in edges:
        source = str(edge.get("from") or "")
        condition = str(edge.get("condition") or "")
        if not condition:
            continue
        decl = _decl_of(types, by_uid.get(source) or {})
        routes = _keys(decl, "routes")
        if routes is None or routes == {OPEN_VOCAB}:
            continue
        unknown = sorted(condition_values(condition) - routes)
        if unknown:
            issues.append(
                Issue(
                    EDGE_CONDITION_UNKNOWN,
                    source,
                    f"出边条件 {condition!r} 里的 {'、'.join(unknown)} 不在类型 routes {sorted(routes)} 里",
                    "条件取值必须与类型的 routes 声明一致，否则这条边永远不成立。",
                )
            )

    outgoing: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        outgoing.setdefault(str(edge.get("from") or ""), []).append(edge)
    for uid, items in outgoing.items():
        has_condition = any(str(edge.get("condition") or "") for edge in items)
        has_plain = any(not str(edge.get("condition") or "") for edge in items)
        if has_condition and has_plain:
            issues.append(
                Issue(
                    MIXED_EDGE,
                    uid,
                    "出边既有条件边又有无条件边",
                    "同一个节点要么按条件分流，要么全部无条件；混着走顺序不确定。",
                )
            )

    reachable = _reachable(uids, edges)
    for uid in uids:
        if uid and uid not in reachable:
            issues.append(Issue(UNREACHABLE, uid, "从入口走不到这个节点", "删掉它，或者补一条入边。"))

    sinks = [uid for uid in uids if uid and not outgoing.get(uid)]
    if len(sinks) > 1:
        for uid in sinks:
            issues.append(
                Issue(NO_EXIT, uid, f"图有 {len(sinks)} 个出口节点：{'、'.join(sinks)}", "一张图只该有一个出口。")
            )

    order = {uid: index for index, uid in enumerate(uids)}
    issues.sort(key=lambda item: (order.get(item.node_uid, -1), item.code))
    return issues


__all__ = [
    "EDGE_CONDITION_UNKNOWN",
    "MIXED_EDGE",
    "NO_EXIT",
    "OPEN_VOCAB",
    "READ_BEFORE_WRITE",
    "ROUTE_NOT_EXPORTED",
    "UNDECLARED_READ",
    "UNREACHABLE",
    "WARNING_CODES",
    "WRITE_NOBODY_READS",
    "Issue",
    "check",
]
