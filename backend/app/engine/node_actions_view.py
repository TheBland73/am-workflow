"""节点读取与投影：依赖图遍历、动作矩阵、``GET /nodes/{id}`` 的响应形状。

从 ``engine.node_actions`` 拆出（公共模块 1）。这里全是"只读"逻辑：不改状态、不发事件，
所以可以和写入路径分开读；写入路径（``apply_*``）在 ``engine.node_actions`` 里。
"""
from __future__ import annotations

from sqlalchemy.orm import Session, object_session

from app.db.models import (
    Artifact,
    Event,
    Gate,
    Message,
    Node,
    NodeAttempt,
    Run,
)

from .node_actions_common import (
    RECOVERABLE_RUN_STATUS,
    TERMINAL_RUN_STATUS,
    NodeActionError,
    _children_by_key,
    _iso,
    _node_ref,
)


def load_node(s: Session, node_id: int) -> Node:
    node = s.get(Node, node_id)
    if node is None:
        raise NodeActionError(
            "node_not_found",
            f"节点不存在：{node_id}",
            hint="确认节点 id 是否正确，或刷新运行快照后重试",
            details={"node_id": node_id},
        )
    return node


def downstream_nodes(nodes: list[Node], node_key: str) -> list[Node]:
    """依赖图上 node_key 的所有下游节点（含间接）。

    遍历顺序与 gates._downstream 完全一致（同一 BFS 实现），保证 decide_gate 的
    reject 重置行为逐字节等价。
    """
    by_key = {node.node_key: node for node in nodes}
    children = _children_by_key(nodes)
    result: list[str] = []
    stack = list(children.get(node_key, []))
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.append(current)
        stack.extend(children.get(current, []))
    return [by_key[key] for key in result if key in by_key]


def upstream_keys(node: Node, nodes: list[Node]) -> list[str]:
    """node 的所有上游节点 key（含间接，按依赖深度优先顺序）。"""
    by_key = {item.node_key: item for item in nodes}
    result: list[str] = []
    stack = [key for key in (node.deps_json or []) if key in by_key]
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.append(current)
        stack.extend(key for key in (by_key[current].deps_json or []) if key in by_key)
    return result


def collect_open_gates(s: Session, node_id: int) -> list[Gate]:
    return (
        s.query(Gate)
        .filter(Gate.node_id == node_id, Gate.status == "open")
        .order_by(Gate.id.asc())
        .all()
    )


def _has_output_artifact(s: Session, node: Node) -> bool:
    """会议节点是否已经产出过工件（任意版本）。

    跳过会议等于让下游在没有会议产出（纪要 / 方案 / 评审报告）的情况下继续；
    详设 §6.7 要求"产出工件已存在才允许跳过"。
    """
    return (
        s.query(Artifact.id)
        .filter(Artifact.run_id == node.run_id, Artifact.created_by_node == node.node_key)
        .first()
        is not None
    )


def action_flags(node: Node, run: Run) -> dict:
    """按 §2 矩阵推导 can_*；run 真终态时全部为 False（failed 恢复后仍可操作）。"""
    run_terminal = run is None or (
        run.status in TERMINAL_RUN_STATUS and run.status not in RECOVERABLE_RUN_STATUS)
    status = node.status
    is_gate = node.type == "HUMAN_GATE"
    session = object_session(node)
    gate_open = bool(session and is_gate and collect_open_gates(session, node.id))

    def allowed(action: str) -> bool:
        if run_terminal:
            return False
        if action == "retry":
            # pending 尚未执行（改反馈请用 feedback）；running 不可重入
            if gate_open:
                return False
            return status not in ("pending", "running")
        if action == "reset":
            if gate_open:
                return False
            return status != "running"
        if action == "skip":
            # HUMAN_GATE 一律不可跳过；skipped 幂等重放
            if is_gate:
                return False
            # 会议节点：还没有产出工件时不可跳过（下游会缺输入）
            if node.type == "MEETING" and (
                session is None or not _has_output_artifact(session, node)
            ):
                return False
            return status in ("pending", "waiting_human", "skipped")
        if action == "feedback":
            return status not in ("running", "skipped")
        if action == "edit_config":
            if status == "running":
                return False
            # 人工门挂起时配置走门审批接口，节点级配置编辑不可用
            return not (is_gate and status == "waiting_human")
        return False

    return {
        "can_retry": allowed("retry"),
        "can_reset": allowed("reset"),
        "can_skip": allowed("skip"),
        "can_feedback": allowed("feedback"),
        "can_edit_config": allowed("edit_config"),
    }


def build_node_detail(s: Session, node: Node, *, messages: int = 40,
                      events: int = 20) -> dict:
    """GET /nodes/{id} 的响应投影：现有字段全部保留 + §3 新增字段。"""
    run = s.get(Run, node.run_id)
    attempts = (
        s.query(NodeAttempt)
        .filter(NodeAttempt.node_id == node.id)
        .order_by(NodeAttempt.attempt_no.asc())
        .all()
    )
    msg_limit = max(1, min(int(messages), 200))
    rows = (
        s.query(Message)
        .filter(Message.node_id == node.id)
        .order_by(Message.id.desc())
        .limit(msg_limit)
        .all()
    )
    nodes = (
        s.query(Node)
        .filter(Node.run_id == node.run_id)
        .order_by(Node.order_index.asc(), Node.id.asc())
        .all()
    )
    upstream_set = set(upstream_keys(node, nodes))
    upstream = [_node_ref(item) for item in nodes if item.node_key in upstream_set]
    downstream = downstream_nodes(nodes, node.node_key)
    downstream.sort(key=lambda item: (item.order_index or 0, item.id))
    open_gates = collect_open_gates(s, node.id)
    open_gate = None
    if open_gates:
        gate = open_gates[0]
        open_gate = {
            "id": gate.id,
            "node_id": gate.node_id,
            "node_key": node.node_key,
            "status": gate.status,
        }
    event_limit = max(0, min(int(events), 200))
    event_rows: list[Event] = []
    if event_limit:
        # 取最近 N 条再按 seq 升序输出：运行中节点的事件流更有用，且满足契约「seq 升序」。
        event_rows = (
            s.query(Event)
            .filter(Event.run_id == node.run_id, Event.node_id == node.id)
            .order_by(Event.seq.desc())
            .limit(event_limit)
            .all()
        )
        event_rows.reverse()
    artifact_kinds = [
        kind
        for (kind,) in (
            s.query(Artifact.kind)
            .filter(Artifact.run_id == node.run_id,
                    Artifact.created_by_node == node.node_key)
            .distinct()
            .order_by(Artifact.kind.asc())
            .all()
        )
    ]
    return {
        # —— 现有字段全部保留 ——
        "id": node.id, "run_id": node.run_id, "node_key": node.node_key,
        "type": node.type, "name": node.name, "phase": node.phase,
        "status": node.status, "deps": list(node.deps_json or []),
        "wave": node.wave, "config": node.config_json or {},
        "assignee": node.assignee_json or {},
        "attempts": [
            {
                "id": attempt.id, "attempt_no": attempt.attempt_no,
                "model_id": attempt.model_id, "status": attempt.status,
                "error": attempt.error,
                "started_at": _iso(attempt.started_at),
                "finished_at": _iso(attempt.finished_at),
                "tokens_in": attempt.tokens_in, "tokens_out": attempt.tokens_out,
            }
            for attempt in attempts
        ],
        "messages": [
            {
                "role": row.role,
                "content": (row.content_json or {}).get("content", ""),
                "tool_call_id": (row.content_json or {}).get("tool_call_id"),
            }
            for row in reversed(rows)
        ],
        # —— 新增字段（§3）——
        "max_attempts": node.max_attempts,
        "order_index": node.order_index,
        "run_status": run.status if run is not None else "",
        "upstream": upstream,
        "downstream": [_node_ref(item) for item in downstream],
        "open_gate": open_gate,
        **action_flags(node, run),
        "events": [
            {
                "seq": row.seq,
                "ts": _iso(row.ts),
                "type": row.type,
                "node_id": row.node_id,
                "node_key": node.node_key,
                "payload": row.payload_json or {},
            }
            for row in event_rows
        ],
        "artifact_kinds": artifact_kinds,
    }
