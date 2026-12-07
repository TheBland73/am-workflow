"""图上的 routes：条件边（`when`）决定下游跑不跑（P1-3 / D2）。

以前业务分支藏在代码里——`gates.decide_gate` 按 `node.config["routes"]` 现算该跳
过哪些节点，`scheduling` 又按 `verdict` 现算回流目标。同一个判断散在两个地方，
图上「某条边在什么条件下成立」这件事在运行时根本读不到。

这个模块把判断收回一处：

- 边的形状：`{"from", "to", "kind", "label", "condition"}`，`condition` 是
  `{"verdict": "approve"}` / `{"status": "pass"}` 这类**键值对**；没有 `condition`
  的边是无条件边（主干流程）。
- 判定：一个节点跑完后，用它的结果状态去比对出边；不比对的出边指向的下游，若它的
  **所有**入边都是条件边且没有一条成立，就被剪掉（置 `skipped`），并链式向下传播。
- 主干的 join 点安全：只要该节点还有一条无条件入边，它就不被剪。

状态取值一律按字符串比（`verdict` / `status`），大小写与首尾空白都不敏感——判定
来源是模型返回与人工决定，写法不统一是常态。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

TERMINAL_STATUSES = frozenset({"done", "skipped"})


class RouteError(RuntimeError):
    """条件边的形状坏了（不是 dict、两边缺 from/to）。"""


def condition_of(edge: dict) -> dict[str, str]:
    """取出边上的条件；`None`/`""`/`{}` 表示无条件边。

    两种写法都认：编译期注入的是字符串（`plan_graph._shape()` 里
    `"verdict == block"`），计划文档里手写的可以是键值对。字符串只支持
    `key == value`，多个用 `and` 连（够了——再复杂的判断该做成节点，不该塞边里）。
    """
    raw = edge.get("condition")
    if raw in (None, "", {}):
        return {}
    if isinstance(raw, dict):
        return {str(key): str(value) for key, value in raw.items()}
    if isinstance(raw, str):
        parsed: dict[str, str] = {}
        for piece in raw.split(" and "):
            piece = piece.strip()
            if not piece:
                continue
            if "==" not in piece:
                raise RouteError(f"条件写不成 key == value：{piece!r}")
            key, _, value = piece.partition("==")
            parsed[key.strip()] = value.strip().strip("'\"")
        return parsed
    raise RouteError(f"条件必须是键值对或 key == value 字符串：{raw!r}")


def _norm(value: Any) -> str:
    return str(value if value is not None else "").strip().lower()


def matches(condition: dict[str, str], state: dict) -> bool:
    """无条件边恒成立；有条件边要求每条键值都对上（AND 语义）。"""
    if condition in (None, "", {}):
        return True
    if isinstance(condition, str):
        condition = condition_of({"condition": condition})
    if not isinstance(condition, dict):
        raise RouteError(f"条件必须是键值对：{condition!r}")
    normalised = {_norm(key): _norm(value) for key, value in (state or {}).items()}
    return all(normalised.get(_norm(key), "") == _norm(value)
               for key, value in condition.items())


def targets(edges: list[dict], source: str, state: dict) -> list[str]:
    """从 `source` 出发、当前状态下成立的出边目标（去重保序）。"""
    out: list[str] = []
    for edge in edges:
        if str(edge.get("from") or "") != source:
            continue
        if matches(condition_of(edge), state) and str(edge.get("to") or "") not in out:
            out.append(str(edge.get("to") or ""))
    return [item for item in out if item]


def plan_skips(edges: list[dict], source: str, state: dict,
               statuses: dict[str, str] | None = None) -> list[str]:
    """算出这一轮该剪掉的下游节点（不动库，纯函数）。

    规则：一个节点被剪，当且仅当它的**每条**入边都带条件、且没有一条在当前状态下
    成立。主干 join 点只要有一条无条件入边就留下。被剪的节点自身再向下传播
    （它的出边按 `{"status": "skipped"}` 参与判定）。
    """
    done = {key for key, value in (statuses or {}).items() if value in TERMINAL_STATUSES}
    incoming: dict[str, list[dict]] = defaultdict(list)
    for edge in edges:
        incoming[str(edge.get("to") or "")].append(edge)

    skip: set[str] = set()
    current: dict[str, dict] = {source: dict(state or {})}
    changed = True
    while changed:
        changed = False
        for node_key, edges_in in incoming.items():
            if not node_key or node_key in skip or node_key == source:
                continue
            if node_key in done:
                continue
            real = [edge for edge in edges_in if str(edge.get("from") or "") != node_key]
            if not real or not all(condition_of(edge) for edge in real):
                continue
            sources = {str(edge.get("from") or "") for edge in real}
            # 上游还有节点没跑：现在判不了，等它跑完再说。
            if any(name not in current for name in sources):
                continue
            if any(matches(condition_of(edge), current[str(edge.get("from") or "")])
                   for edge in real):
                continue
            skip.add(node_key)
            current[node_key] = {"status": "skipped"}
            changed = True
    return sorted(skip)


def apply(run_id: str, source: str, state: dict, edges: list[dict] | None = None) -> list[str]:
    """按快照里的条件边剪掉该剪的下游，返回被剪的 node_key 列表。

    库与事件都在这里收口：调用方只管把「刚跑完的节点 + 它的结果状态」交进来。
    """
    from app.db.base import session_scope
    from app.db.models import Node
    from app.engine import snapshot

    if edges is None:
        body = snapshot.load(run_id)
        edges = list((body or {}).get("edges") or [])
    if not edges:
        return []

    with session_scope() as s:
        rows = {row.node_key: row for row in s.query(Node).filter(Node.run_id == run_id).all()}
        statuses = {key: str(row.status or "") for key, row in rows.items()}
        skips = plan_skips(edges, source, state, statuses)
        hit: list[tuple[int, str]] = []
        for key in skips:
            row = rows.get(key)
            if row is None or row.status in ("done", "skipped", "running", "waiting_human"):
                continue
            row.status = "skipped"
            hit.append((row.id, key))

    if hit:
        _emit_skips(run_id, hit, state)
    return [key for _, key in hit]


def _emit_skips(run_id: str, hit: list[tuple[int, str]], state: dict) -> None:
    """发 `node_finished(skipped=True)`：运行侧要知道「这条分支没走」，不能静默。"""
    from app.engine import events

    reason = {key: value for key, value in (state or {}).items()
              if key in ("verdict", "status", "route")}
    for node_id, key in hit:
        events.emit_sync(run_id, "node_finished", node_id, {
            "node_key": key, "skipped": True, "route": reason.get("route") or "",
            "reason": reason,
        })
