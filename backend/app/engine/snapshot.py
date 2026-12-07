"""Run 的图快照：建运行时定格一次，之后整场只读这份文件。

为什么要有它（P1-1 / D3 的运行期一半）：

- `plan_graphs.document` 是**计划**的唯一真相，`nodes`/`edges` 行是它的投影；
- 一次运行被建起来之后，**执行期间能改动的只有状态**（`nodes.status`、`nodes.config_json`
  里的 feedback/retry_at），拓扑（有哪些节点、依赖、波次、顺序）必须冻结在磁盘上——
  否则「运行到一半有人在画布上删了个节点」就会静默改变这次运行的含义，回放也对不上账；
- 因此快照只在建 Run 时写一次（`freeze`），之后谁都不能覆盖它。改图要用 `fork`：
  另起一条 Run，取当时的真相重新定格。这条规则让「运行中改图」在结构上不可能，
  而不是靠调用方自觉。

文件位置：`<storage_root>/runs/<run_id>/graph.snapshot.json`。写入必须走唯一写入口
（`artifacts.writer.put_text`），与 D4 一致；快照本身带 `sha256`，`hash_of()` 供对账。

形状（与 `engine/run_spec.py` 的 `RunSpec` 同构，外加拓扑与冻结信息）：

    {
      "schema": 1,
      "run_id": "...",
      "template_key": "sdlc_v1",
      "definition_hash": "<64 hex>",
      "frozen_at": "2026-...T...+00:00",
      "nodes": [{"node_key","type_key","kind","name","phase","deps","wave",
                 "order_index","max_attempts","assignee"}],
      "edges": [{"from","to","kind","label","condition"}],
      "params": {...},
      "budget_tokens": 123456
    }

`nodes[*].deps` 是调度用的拓扑来源；`edges` 带上 kind/label/condition，将来 `routes`
真正驱动执行时直接读它，不再回查计划行。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.artifacts import writer
from app.db.models import Node, Run, Workflow
from app.engine.graph_spec import content_hash
from app.engine.run_spec import DEFAULT_EDGE_KIND, DEFAULT_TEMPLATE_KEY
from app.storage import run_dir

__all__ = [
    "SNAPSHOT_FILE",
    "SCHEMA_VERSION",
    "SnapshotError",
    "freeze",
    "hash_of",
    "load",
    "snapshot_path",
    "topology",
]

#: 快照文件名。整场只读它，改图走 fork。
SNAPSHOT_FILE = "graph.snapshot.json"

#: 快照形状版本。改字段就要升它，并在 `load()` 里给出迁移路径。
SCHEMA_VERSION = 1


class SnapshotError(RuntimeError):
    """快照层面的结构性错误：已冻结却要重写、文件坏掉、与节点行对不上。"""


def snapshot_path(run_id: str):
    """这条运行快照的绝对路径。"""
    return run_dir(run_id) / SNAPSHOT_FILE


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def _node_payload(row: Node) -> dict[str, Any]:
    config = dict(row.config_json or {})
    return {
        "node_key": row.node_key,
        "type_key": str(config.get("type_key") or ""),
        "kind": row.type,
        "name": row.name,
        "phase": row.phase,
        "deps": [str(dep) for dep in (row.deps_json or [])],
        "wave": int(row.wave) if isinstance(row.wave, int) else 1,
        "order_index": int(row.order_index or 0),
        "max_attempts": int(row.max_attempts or 3),
        "assignee": dict(row.assignee_json or {}),
    }


def _plan_edges(session: Session, plan_id: str | None) -> list[dict[str, Any]]:
    """计划侧的边：带 kind/label/condition 的那一份（P1-3 起 `routes` 读它）。

    计划行的 `condition` 是编译期写进来的字符串（如 ``verdict == block``），
    快照照抄，不在定格时解释——解释发生在运行时，且只有一个地方（`engine.routes`）。
    """
    if not plan_id:
        return []
    from app.db.models import PlanEdge

    rows = (
        session.query(PlanEdge)
        .filter(PlanEdge.plan_id == plan_id)
        .order_by(PlanEdge.id.asc())
        .all()
    )
    return [
        {
            "from": row.from_node,
            "to": row.to_node,
            "kind": row.kind,
            "label": row.label or "",
            "condition": row.condition or "",
        }
        for row in rows
    ]


def _edge_payload(rows: list[Node], *, deps_owner: dict[str, list[str]],
                  plan_edges: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """边：有计划就照抄计划侧的边（带条件），没有就按节点依赖合成前行边。

    模板直跑没有边类型，一律 `flow`；计划直跑必须保留 `rework/reject/approve`
    与它们的 `condition`，否则运行期无从判断「这条分支该不该走」。
    """
    if plan_edges:
        return [dict(item) for item in plan_edges]
    edges: list[dict[str, Any]] = []
    for row in rows:
        for dep in deps_owner.get(row.node_key, []):
            edges.append(
                {
                    "from": dep,
                    "to": row.node_key,
                    "kind": DEFAULT_EDGE_KIND,
                    "label": "",
                    "condition": "",
                }
            )
    return edges


def payload(session: Session, run_id: str, *, template_key: str | None = None) -> dict[str, Any]:
    """按当前节点行算出一份快照内容（不落盘）。节点行为空时抛 `SnapshotError`。"""
    run = session.get(Run, run_id)
    if run is None:
        raise SnapshotError(f"运行不存在：{run_id}")
    rows = (
        session.query(Node)
        .filter(Node.run_id == run_id)
        .order_by(Node.order_index.asc(), Node.id.asc())
        .all()
    )
    if not rows:
        raise SnapshotError(f"运行没有任何节点，无法定格快照：{run_id}")

    nodes = [_node_payload(row) for row in rows]
    deps_owner = {item["node_key"]: list(item["deps"]) for item in nodes}
    edges = _edge_payload(rows, deps_owner=deps_owner, plan_edges=_plan_edges(session, run.plan_id))
    key = template_key
    if key is None:
        workflow = session.get(Workflow, run.workflow_id) if run.workflow_id else None
        key = (workflow.template_key if workflow is not None else None) or DEFAULT_TEMPLATE_KEY
    body: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "run_id": run_id,
        "template_key": key,
        "definition_hash": run.definition_hash or content_hash(
            {"nodes": nodes, "edges": edges}
        ),
        "frozen_at": _utc_iso(),
        "nodes": nodes,
        "edges": edges,
        "params": dict(run.config_json or {}),
        "budget_tokens": run.budget_tokens or None,
    }
    return body


def freeze(session: Session, run_id: str, *, template_key: str | None = None) -> dict[str, Any]:
    """把这次运行的图定格到磁盘；**只允许一次**。

    已存在快照时抛 `SnapshotError`——不是「顺手覆盖」而是「要用 fork」：覆盖快照等于
    改写一条已经发生过的运行的拓扑，回放与判据都会失效。
    """
    path = snapshot_path(run_id)
    if path.exists():
        raise SnapshotError(f"运行 {run_id} 的图快照已冻结，改图请 fork 新运行：{path}")

    body = payload(session, run_id, template_key=template_key)
    text = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    writer.put_text(path, text, run_id=run_id, kind="graph_snapshot", writer="engine.snapshot")

    run = session.get(Run, run_id)
    if run is not None and not run.definition_hash:
        run.definition_hash = str(body["definition_hash"])[:64]
    return body


def load(run_id: str) -> dict[str, Any] | None:
    """读快照；没有（历史运行）返回 None，由调用方回落到节点行。"""
    path = snapshot_path(run_id)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SnapshotError(f"读不了图快照 {path}：{exc.strerror or exc}") from exc
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SnapshotError(f"图快照不是合法 JSON：{path}：{exc}") from exc
    if not isinstance(body, dict) or body.get("run_id") != run_id:
        raise SnapshotError(f"图快照与运行不匹配：{path}")
    schema = body.get("schema")
    if schema != SCHEMA_VERSION:
        raise SnapshotError(f"图快照版本不支持：{path} 是 {schema}，本代码只认 {SCHEMA_VERSION}")
    return body


def hash_of(run_id: str) -> str | None:
    """快照的 sha256（用于对账「跑的是不是同一张图」）；没有快照返回 None。"""
    return writer.sha256_of(snapshot_path(run_id))


def node_view(run_id: str, rows) -> list[dict]:
    """把「快照拓扑 + 节点行状态」拼成调度视图（`_load` 的唯一实现）。

    拓扑（`deps`/`wave`/`max_attempts`/顺序）只认快照；`type/name/phase/status/assignee/config`
    只认行。快照里记着而表里缺行 → `SnapshotError`（库被改过，不许静默跳过）；表里有而
    快照没有的行一律忽略——那正是「行不再是拓扑来源」的意思。没有快照（P1-1 之前建的
    运行）才回落成整份读行。
    """
    frozen = topology(run_id)
    if frozen is None:
        return [
            {
                "id": n.id, "node_key": n.node_key, "type": n.type, "name": n.name,
                "phase": n.phase, "status": n.status, "assignee": n.assignee_json or {},
                "deps": list(n.deps_json or []), "config": n.config_json or {},
                "max_attempts": n.max_attempts, "wave": n.wave,
            }
            for n in rows
        ]
    by_key = {row.node_key: row for row in rows}
    view: list[dict] = []
    for item in frozen:
        key = str(item.get("node_key") or "")
        row = by_key.get(key)
        if row is None:
            raise SnapshotError(f"运行 {run_id} 的快照节点 {key} 在 nodes 表里没有对应行")
        view.append({
            "id": row.id, "node_key": row.node_key, "type": row.type, "name": row.name,
            "phase": row.phase, "status": row.status, "assignee": row.assignee_json or {},
            "deps": [str(dep) for dep in (item.get("deps") or [])],
            "config": row.config_json or {},
            "max_attempts": int(item.get("max_attempts") or 3),
            "wave": item.get("wave"),
        })
    return view


def topology(run_id: str) -> list[dict[str, Any]] | None:
    """调度要的拓扑（顺序、依赖、波次）；没有快照返回 None。"""
    body = load(run_id)
    if body is None:
        return None
    return sorted(body.get("nodes") or [], key=lambda item: int(item.get("order_index") or 0))
