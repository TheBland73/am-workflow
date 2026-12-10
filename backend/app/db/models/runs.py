"""一次运行的骨架：run / node / attempt / task / event / artifact / gate / message。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.defaults import new_run_id, utcnow


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(24), primary_key=True, default=new_run_id)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id"))
    status: Mapped[str] = mapped_column(String(30), default="created")
    current_phase: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idea_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    budget_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # S18（03 R9）：美元预算上限；0 = 不限。实际花费逐 attempt 累加在 node_attempts.usd。
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 编排来源：非编排产生的运行（模板直跑 / 历史 legacy）三列全空。
    # 这里不加 ForeignKey：plans.run_id 已经指向 runs.id，双向约束会在 create_all 时成环。
    plan_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    plan_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    definition_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 运行级配置（PR16 D3）：模板顶层 params 在建 run 时落到这里，PATCH /runs/{id}/config 改它。
    # 旧库由 db/base.py 的 _ensure_columns() 补列，老行是 NULL，读取处要兜底。
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # 运行代次（S14 · 02 C7）：rewind_checkpoint 或 git 回滚的 reject 时 +1。
    # 门决策的 target_hash 含它，代次一变，账本里所有旧决策重算都不匹配（重放返回 409）。
    epoch: Mapped[int] = mapped_column(Integer, default=0)


class Node(Base):
    __tablename__ = "nodes"
    __table_args__ = (UniqueConstraint("run_id", "node_key", name="uq_node_run_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    node_key: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(160))
    phase: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(30), default="pending")
    assignee_json: Mapped[dict] = mapped_column(JSON, default=dict)
    deps_json: Mapped[list] = mapped_column(JSON, default=list)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    wave: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NodeAttempt(Base):
    __tablename__ = "node_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 心跳：执行期由编排器周期刷新，用于崩溃/僵尸 attempt 判定与耗时诊断。
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    # 可空：这一列是后来用 ALTER TABLE 补的，补列之前就存在的行是 NULL，读取处要兜底
    cached_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    # S18（03 R9）：本次尝试的美元成本（按模型单价 × token 累加）；旧行由补列得到 NULL。
    usd: Mapped[float | None] = mapped_column(Float, nullable=True, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (UniqueConstraint("run_id", "task_uid", name="uq_task_run_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    task_uid: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    deps_json: Mapped[list] = mapped_column(JSON, default=list)
    design_section: Mapped[str | None] = mapped_column(String(120), nullable=True)
    test_cases_json: Mapped[list] = mapped_column(JSON, default=list)
    assignee_json: Mapped[dict] = mapped_column(JSON, default=dict)
    node_key: Mapped[str] = mapped_column(String(16), default="dev")
    wave: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_event_run_seq"),
        Index("ix_event_run_seq", "run_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    type: Mapped[str] = mapped_column(String(60))
    node_id: Mapped[int | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True
    )
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    path: Mapped[str] = mapped_column(String(500))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Gate(Base):
    __tablename__ = "gates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    # 会议内确认点所属的会议；人工门与兜底转人工的门为空。不加外键：老库靠启动时 ALTER TABLE 补列，
    # SQLite 不能给已有的表补外键，加了会让新旧库的约束不一致
    meeting_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="open")
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str | None] = mapped_column(String(40), nullable=True)   # 确认点类型；旧门为空
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)        # 挂起时给判定者看的内容
    decision_json: Mapped[dict] = mapped_column(JSON, default=dict)       # 做出的决定
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # S13：决策单的锚点。status 值域不扩（open/approved/rejected），waive / accept_risk
    # 等动作靠 decision_json.action 区分。老库由 _ensure_columns() 补列，老行读作 NULL。
    epoch: Mapped[int] = mapped_column(Integer, default=0)
    target_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requested_actions: Mapped[list] = mapped_column(JSON, default=list)


class GateDecision(Base):
    """门的决策账本：一门对多决策，只追加不更新（S13 · 02 C1）。

    ``gates.decision_json`` 仍保留给旧读点；账本才是可重放、可追溯的真相。
    ``(gate_id, idempotency_key)`` 唯一，重复提交返回既有行而不是再做一次状态迁移。
    """

    __tablename__ = "gate_decisions"
    __table_args__ = (
        UniqueConstraint("gate_id", "idempotency_key", name="uq_gate_decision_idem"),
        Index("ix_gate_decision_target", "run_id", "target_kind", "target_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    gate_id: Mapped[int] = mapped_column(ForeignKey("gates.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(80))
    target_kind: Mapped[str] = mapped_column(String(24))
    target_id: Mapped[str] = mapped_column(String(120))
    target_hash: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(64))
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    epoch: Mapped[int] = mapped_column(Integer, default=0)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 条目级 journal（S16 · 03 R4）：kind 封闭 13 种，status 封闭 7 种。
# 两个集合只活在消息条目域，不进 Run / Plan / Node 三个状态机。
JOURNAL_KINDS = (
    "system", "user", "assistant_text", "assistant_tool_calls",
    "tool_result", "tool_error", "retry_notice", "step_limit_notice",
    "compaction_summary", "compaction_marker", "finish", "usage", "evidence_ref",
)
JOURNAL_STATUSES = (
    "pending", "running", "ok", "error", "superseded", "abandoned", "skipped",
)
# 迁移矩阵：from -> 允许的 to。三个终态（superseded/abandoned/skipped）不再迁出；
# 原地不动（from == to）永远允许。只有 ok 可被续跑重放。
JOURNAL_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"running", "abandoned", "skipped"}),
    "running": frozenset({"ok", "error", "abandoned"}),
    "ok": frozenset({"superseded"}),
    "error": frozenset({"superseded", "abandoned"}),
    "superseded": frozenset(),
    "abandoned": frozenset(),
    "skipped": frozenset(),
}


def journal_can_transition(source: str, target: str) -> bool:
    """条目状态能否从 source 迁到 target；未知状态一律拒绝。"""
    if source == target:
        return source in JOURNAL_STATUSES
    return target in JOURNAL_TRANSITIONS.get(source, frozenset())


def journal_transition(source: str, target: str) -> str:
    """运行期强制迁移矩阵：非法迁移抛 ValueError，合法时返回 target 便于赋值。"""
    if not journal_can_transition(source, target):
        raise ValueError(f"非法 journal 状态迁移：{source!r} -> {target!r}")
    return target


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # 唯一索引只约束 journal 写入的条目（item_key 非空）。默认关时 _save_message
        # 仍走原语义、新列留默认值（item_key=''），不能因为历史多条空键互撞。
        Index(
            "ux_messages_item", "node_id", "attempt_id", "item_key",
            unique=True, sqlite_where=text("item_key <> ''"),
        ),
        Index("ix_messages_node_seq", "node_id", "item_key", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("node_attempts.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(30))
    content_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # S16 条目级 journal。旧库由 db/base.py 的 _ensure_columns() 补列并回填
    # item_key='m'||id，新列在老行上取默认值。
    item_key: Mapped[str] = mapped_column(String(120), default="", server_default="")
    kind: Mapped[str] = mapped_column(
        String(40), default="assistant_text", server_default="assistant_text")
    status: Mapped[str] = mapped_column(String(20), default="ok", server_default="ok")
    seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
