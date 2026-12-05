"""节点级人工动作：状态矩阵、状态迁移、下游重置与详情投影（节点交互增量 · 公共模块 1）。

设计约束（见 CONTRACT.md §1/§2）：
- 本模块只做「矩阵校验 + 事务内 ORM 变更」；``emit()`` 与 ``orchestrator.kick()`` 由 API 层
  在事务提交之后执行（短事务，避免单连接池上的长事务）；
- 不改调度器语义：动作只把节点改回 ``pending`` / 置 ``skipped``，让既有 ``_loop`` 继续推进；
- 不新增表/列（零迁移）：审计复用 ``events``；
- ``config_json`` 同时承载执行参数与调度状态，本模块只清理调度键，绝不碰执行参数。

实现按「只读投影 / 共享底座 / 事务内写入」拆到同目录三个模块，本文件仍是唯一出口：
``from app.engine.node_actions import X`` 的调用方一行都不用改。
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session, object_session

from app.db.models import Artifact as Artifact
from app.db.models import Event as Event
from app.db.models import Gate, Node, Run, Task
from app.db.models import Message as Message
from app.db.models import NodeAttempt as NodeAttempt
from app.engine.feedback import with_feedback
from app.engine.run_status import set_run_status

from .node_actions_common import (
    _RESETTABLE_STATUSES as _RESETTABLE_STATUSES,
)
from .node_actions_common import (
    _SCHEDULING_KEYS as _SCHEDULING_KEYS,
)
from .node_actions_common import (
    PROTECTED_CONFIG_KEYS as PROTECTED_CONFIG_KEYS,
)
from .node_actions_common import (
    RECOVERABLE_RUN_STATUS as RECOVERABLE_RUN_STATUS,
)
from .node_actions_common import (
    TERMINAL_RUN_STATUS as TERMINAL_RUN_STATUS,
)
from .node_actions_common import (
    NodeActionError as NodeActionError,
)
from .node_actions_common import (
    _children_by_key as _children_by_key,
)
from .node_actions_common import (
    _clean_scheduling_config as _clean_scheduling_config,
)
from .node_actions_common import (
    _iso as _iso,
)
from .node_actions_common import (
    _node_ref as _node_ref,
)
from .node_actions_view import (
    _has_output_artifact as _has_output_artifact,
)
from .node_actions_view import (
    action_flags as action_flags,
)
from .node_actions_view import (
    build_node_detail as build_node_detail,
)
from .node_actions_view import (
    collect_open_gates as collect_open_gates,
)
from .node_actions_view import (
    downstream_nodes as downstream_nodes,
)
from .node_actions_view import (
    load_node as load_node,
)
from .node_actions_view import (
    upstream_keys as upstream_keys,
)


# ---------------- 内部辅助 ----------------
def _session_of(node: Node) -> Session:
    session = object_session(node)
    if session is None:
        raise RuntimeError("节点对象未绑定会话：apply_* 必须在 session_scope() 内调用")
    return session


def stamp_human_retry(config: dict | None) -> dict:
    """记下"人刚刚要求再跑一次"的时刻（公共实现，升级门 approve 也走这里）。

    调度器用它区分两种同因失败：人工处理过之前的那次（该熔断）
    与人工明确重试之后的这次（该重新给机会）。格式固定为 UTC、秒级、带 ``+00:00`` 后缀
    （``2026-12-05T09:35:43+00:00``）：``orchestrator._human_retry_since`` 用
    ``datetime.fromisoformat`` 解析后去掉时区，再与门上的 ``decided_at`` 截到秒比较；
    多一份格式就多一处对不齐的隐患（缺陷 run df1209a8dff3 的成因之一）。
    """
    stamped = _clean_scheduling_config(config)
    stamped["last_human_retry_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return stamped


# 旧私有名保留：同仓已有调用/测试按这个名字引用，改名不该连带改它们的语义。
_stamp_human_retry = stamp_human_retry


def _sync_task_status(s: Session, run_id: str, node_key: str, status: str) -> None:
    """dev_<task_uid> 节点与 Task 表双向绑定：同步任务状态（review 报告会读 Task.status）。

    文档现在是读入口的事实源，所以库行改完顺手把同一状态尽力 patch 进 ``task.md``——
    只改库的话，评审报告会按文档里的旧状态决策。写回发生在事务提交之前：宁可让文档先说
    pending（多跑一遍），也不让它停在 done（漏跑）。
    """
    if not node_key.startswith("dev_"):
        return
    task_uid = node_key[len("dev_"):]
    row = (
        s.query(Task)
        .filter(Task.run_id == run_id, Task.task_uid == task_uid)
        .one_or_none()
    )
    if row is not None:
        row.status = status
        from app.engine.runners.common import _write_status_back

        _write_status_back(run_id, task_uid, status)


def _reset_downstream_impl(s: Session, run_id: str, node_key: str, *,
                           sync_tasks: bool = True) -> list[str]:
    nodes = (
        s.query(Node)
        .filter(Node.run_id == run_id)
        .order_by(Node.order_index.asc(), Node.id.asc())
        .all()
    )
    reset_keys: list[str] = []
    for node in downstream_nodes(nodes, node_key):
        if node.status not in _RESETTABLE_STATUSES:
            continue
        node.status = "pending"
        node.config_json = with_feedback(_clean_scheduling_config(node.config_json), None)
        reset_keys.append(node.node_key)
        if sync_tasks:
            _sync_task_status(s, run_id, node.node_key, "pending")
    return reset_keys


def _ensure_run_active(run: Run) -> None:
    if run.status in TERMINAL_RUN_STATUS and run.status not in RECOVERABLE_RUN_STATUS:
        raise NodeActionError(
            "run_terminal",
            f"运行已结束（{run.status}），不能再修改节点",
            hint="终态运行不可复活；如需重跑请新建运行",
            details={"run_id": run.id, "run_status": run.status},
        )


def _ensure_node_not_running(node: Node) -> None:
    if node.status == "running":
        raise NodeActionError(
            "node_running",
            "节点正在运行，不能执行该操作",
            hint="等待当前 attempt 结束，或先停止整个运行",
            details={"node_id": node.id, "node_key": node.node_key},
        )


def _resume_run(s: Session, run: Run) -> None:
    """动作之后把 run 从等待态唤回 running；仍有其他待决门时保持 waiting_human。"""
    if run.status in TERMINAL_RUN_STATUS and run.status not in RECOVERABLE_RUN_STATUS:
        return
    # 会话是 autoflush=False：先 flush 让本事务内关闭门的状态对下面的 count 可见。
    s.flush()
    open_gates = (
        s.query(Gate).filter(Gate.run_id == run.id, Gate.status == "open").count()
    )
    if open_gates:
        return
    # 暂停位优先：清空门只说明「没有卡点了」，不表示用户取消了暂停。
    set_run_status(s, run.id, "running")


# ---------------- 下游 / 门 ----------------
def reset_downstream(s: Session, run_id: str, node_key: str, *,
                     sync_tasks: bool = True) -> list[str]:
    """把 node_key 的下游节点（含间接）重置为 pending，返回被重置的 node_key 列表。

    只重置「已产出/在途」的状态（done/failed/waiting_human/running/ready），
    pending/skipped 原样保留；reset 的语义与 gates.decide_gate 的 reject 分支一致。
    """
    return _reset_downstream_impl(s, run_id, node_key, sync_tasks=sync_tasks)


def close_open_gates(s: Session, node_id: int, *, decided_by: str,
                     feedback: str | None) -> int:
    """关闭节点上所有待决门（复用 approved 状态 + decided_by 记录人工动作用途），返回关闭数。"""
    gates = collect_open_gates(s, node_id)
    if not gates:
        return 0
    now = datetime.now(UTC)
    for gate in gates:
        gate.status = "approved"
        gate.decided_by = decided_by
        gate.decided_at = now
        if feedback is not None:
            gate.feedback = feedback
    return len(gates)


# ---------------- 状态迁移（事务内） ----------------
def _ensure_no_open_gate_bypass(s: Session, node: Node) -> None:
    """人工门上仍有待决门时，禁止用 retry/reset 绕过审批（质量门红线）。"""
    if node.type != "HUMAN_GATE":
        return
    if collect_open_gates(s, node.id):
        raise NodeActionError(
            "gate_open",
            "该人工门仍有待决审批，不能重试或重置",
            hint="请先通过门审批接口 approve/reject 处理，再操作节点",
            details={"node_id": node.id, "node_key": node.node_key},
        )


def apply_retry(node: Node, run: Run, *, feedback: str | None,
                reset_downstream: bool) -> dict:
    """重试：done/waiting_human/skipped → pending；关该节点 open 门；清升级/退避状态。"""
    s = _session_of(node)
    _ensure_run_active(run)
    _ensure_node_not_running(node)
    _ensure_no_open_gate_bypass(s, node)
    if node.status == "pending":
        raise NodeActionError(
            "node_not_retryable",
            "节点仍在待执行状态，无需重试",
            hint="如需补充反馈请用「注入反馈」；如需重跑请用「重置」",
            details={"node_id": node.id, "status": node.status},
        )
    before = node.status
    closed = close_open_gates(
        s, node.id, decided_by="human-retry", feedback=feedback
    )
    config = stamp_human_retry(node.config_json)
    # 与 with_feedback 同一口径：会议运行器靠 feedback_kind/feedback_seq 认出待复议的反馈；
    # 不带反馈的重试要清掉上一次的意见，否则会议会把旧意见再复议一遍。
    config = (with_feedback(config, feedback, "user") if feedback
              else with_feedback(config, None))
    node.config_json = config
    node.status = "pending"
    _resume_run(s, run)
    reset_keys = (
        _reset_downstream_impl(s, run.id, node.node_key) if reset_downstream else []
    )
    return {
        "before": before,
        "after": "pending",
        "reset_nodes": reset_keys,
        "closed_gates": closed,
    }


def apply_reset(s: Session, node: Node, run: Run, *, reset_downstream: bool = True) -> dict:
    """重置：清调度键 → pending（默认级联重置下游，避免旧产物污染）。"""
    _ensure_run_active(run)
    _ensure_node_not_running(node)
    _ensure_no_open_gate_bypass(s, node)
    before = node.status
    node.config_json = stamp_human_retry(node.config_json)
    node.status = "pending"
    # 保留门的原始反馈（升级原因）供审计，人工动作用 decided_by 区分。
    closed = close_open_gates(s, node.id, decided_by="human-reset", feedback=None)
    _resume_run(s, run)
    reset_keys = (
        _reset_downstream_impl(s, run.id, node.node_key) if reset_downstream else []
    )
    return {
        "before": before,
        "after": "pending",
        "reset_nodes": reset_keys,
        "closed_gates": closed,
    }


def apply_skip(s: Session, node: Node, run: Run, *, reason: str | None,
               cascade_downstream: bool = False) -> dict:
    """跳过：置 skipped（下游视同依赖完成）；关 open 门；同步 Task；必要时恢复 run。

    人工门（HUMAN_GATE）一律拒绝：跳过门等于绕过质量门（契约 §2 红线）。
    """
    if node.type == "HUMAN_GATE":
        raise NodeActionError(
            "gate_node_protected",
            "人工门节点不可跳过",
            hint="请通过门审批接口 approve/reject 处理该节点",
            details={"node_id": node.id, "node_key": node.node_key},
        )
    if node.type == "MEETING" and not _has_output_artifact(s, node):
        kind = str((node.config_json or {}).get("artifact") or "").strip()
        raise NodeActionError(
            "meeting_artifact_missing",
            "会议节点还没有产出工件，不能跳过",
            hint=(
                f"先让这场会议至少完成一轮并写出 {kind or '产出工件'}；"
                "否则下游没有可用的输入"
            ),
            details={"node_id": node.id, "node_key": node.node_key, "artifact": kind},
        )
    _ensure_run_active(run)
    _ensure_node_not_running(node)
    if node.status not in ("pending", "waiting_human", "skipped"):
        raise NodeActionError(
            "node_not_skippable",
            "当前状态不能跳过",
            hint="只有 pending / waiting_human / skipped 节点可以跳过",
            details={"node_id": node.id, "status": node.status},
        )
    before = node.status
    if before == "skipped":
        # 幂等重放：不改状态、不重复发事件（由 API 依据 changed 判定）
        return {
            "before": "skipped",
            "after": "skipped",
            "reset_nodes": [],
            "closed_gates": 0,
            "changed": False,
        }
    node.config_json = with_feedback(_clean_scheduling_config(node.config_json), None)
    node.status = "skipped"
    # 有 reason 时覆盖门的反馈，否则保留原始升级原因供审计。
    closed = close_open_gates(
        s, node.id, decided_by="human-skip", feedback=reason
    )
    _sync_task_status(s, run.id, node.node_key, "skipped")
    reset_keys = (
        _reset_downstream_impl(s, run.id, node.node_key) if cascade_downstream else []
    )
    _resume_run(s, run)
    return {
        "before": before,
        "after": "skipped",
        "reset_nodes": reset_keys,
        "closed_gates": closed,
        "changed": True,
    }


def apply_feedback(node: Node, run: Run, *, feedback: str) -> dict:
    """注入反馈：只写 config.feedback，下次 attempt 生效；不重跑、不改节点状态。"""
    _ensure_run_active(run)
    _ensure_node_not_running(node)
    if node.status == "skipped":
        raise NodeActionError(
            "node_not_retryable",
            "节点已跳过，不能注入反馈",
            hint="skipped 节点不会再次执行；如需恢复请先 retry/reset",
            details={"node_id": node.id, "status": node.status},
        )
    if node.status == "done":
        raise NodeActionError(
            "node_not_retryable",
            "节点已完成，注入反馈不会再生效",
            hint="如需按反馈重跑，请先 retry/reset",
            details={"node_id": node.id, "status": node.status},
        )
    # 与 with_feedback 同一口径：会议运行器靠 feedback_kind/feedback_seq 认出待复议的反馈
    node.config_json = with_feedback(node.config_json, feedback, "user")
    return {"before": node.status, "after": node.status, "reset_nodes": []}
