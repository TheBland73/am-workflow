"""ORM 模型，对应设计规格 §4.1 核心表（字段为最小集）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


class ProviderConfig(Base):
    __tablename__ = "provider_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    protocol: Mapped[str] = mapped_column(String(40), default="openai_chat")
    base_url: Mapped[str] = mapped_column(String(500), default="")
    api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra_headers: Mapped[dict] = mapped_column(JSON, default=dict)
    timeout_s: Mapped[int] = mapped_column(Integer, default=60)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=4)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    models: Mapped[list["ModelEntry"]] = relationship(
        back_populates="provider", cascade="all, delete-orphan"
    )


class ModelEntry(Base):
    __tablename__ = "model_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("provider_configs.id", ondelete="CASCADE"))
    model_name: Mapped[str] = mapped_column(String(160))
    display_name: Mapped[str] = mapped_column(String(160), default="")
    context_window: Mapped[int] = mapped_column(Integer, default=32768)
    max_output_tokens: Mapped[int] = mapped_column(Integer, default=4096)
    cap_tools: Mapped[bool] = mapped_column(Boolean, default=True)
    cap_vision: Mapped[bool] = mapped_column(Boolean, default=False)
    cap_json: Mapped[bool] = mapped_column(Boolean, default=True)
    price_in: Mapped[float] = mapped_column(Float, default=0.0)
    price_out: Mapped[float] = mapped_column(Float, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    provider: Mapped[ProviderConfig] = relationship(back_populates="models")


class AgentTemplate(Base):
    __tablename__ = "agent_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role_key: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    system_prompt: Mapped[str] = mapped_column(Text)
    tools_json: Mapped[list] = mapped_column(JSON, default=list)
    memory_scope: Mapped[str] = mapped_column(String(40), default="agent")
    default_model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    max_steps: Mapped[int] = mapped_column(Integer, default=12)
    stop_condition: Mapped[list] = mapped_column(JSON, default=list)
    # 内置模板指纹（内部字段，不进 API 序列化）：用于区分「内置定义未变的行」
    # 与「用户经 PATCH 改过的行」，NULL 表示旧库遗留行（见 engine/templates.py）。
    builtin_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Workflow(Base):
    __tablename__ = "workflows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    template_key: Mapped[str] = mapped_column(String(80), unique=True)
    definition_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # 定义版本：每次 PUT 覆盖定义 +1（初始 1），updated_at 记录最后一次写入时间。
    # 二者都是本轮新增列，老库由 db/base.py 的 _ensure_columns() 补齐并回填。
    version: Mapped[int] = mapped_column(Integer, default=1)
    # 上次从模板文件投影时的指纹：与 definition_json 的指纹不一致 = 用户改过，
    # 启动时的 seed 就不再覆盖（否则界面上的 PUT 活不过一次重启）。
    builtin_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class NodeType(Base):
    """节点类型声明（模板），流程里的节点只是对它的引用。

    设计取舍：内置类型由 engine/node_types/catalog.py 提供，落库只是投影，
    `builtin_hash` 用来区分「内置定义未变」与「用户改过」；用户自建类型
    source="user"，其 executor_key 必须落在原语白名单里 —— 类型可扩展，
    执行能力仍由代码掌握。
    """

    __tablename__ = "node_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type_key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(24), default="exec")
    executor_key: Mapped[str] = mapped_column(String(40), default="prompt")
    description: Mapped[str] = mapped_column(Text, default="")
    inputs_json: Mapped[list] = mapped_column(JSON, default=list)
    outputs_json: Mapped[list] = mapped_column(JSON, default=list)
    config_schema_json: Mapped[list] = mapped_column(JSON, default=list)
    ui_json: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(16), default="user")
    builtin_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    builtin_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )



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
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 编排来源：非编排产生的运行（模板直跑 / 历史 legacy）三列全空。
    # 这里不加 ForeignKey：plans.run_id 已经指向 runs.id，双向约束会在 create_all 时成环。
    plan_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    plan_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    definition_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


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
    status: Mapped[str] = mapped_column(String(30), default="open")
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("node_attempts.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(30))
    content_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(24), primary_key=True, default=new_run_id)
    product_name: Mapped[str] = mapped_column(String(160), default="")
    source_type: Mapped[str] = mapped_column(String(20), default="text")  # artifact/upload/text
    source_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    design_text: Mapped[str] = mapped_column(Text, default="")
    sections_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    raw_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    # 画布坐标：{task_uid: {"x": float, "y": float}}，由前端拖拽后回写。
    layout_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class PlanNode(Base):
    """计划里的一层「节点」：任务的容器。

    计划 → 节点 → 任务（每条任务再有自己的版本历史）。
    节点本身只有「名字 + 类型 + 位置」，不带业务逻辑；
    `type_key` 指向 `node_types`，所以节点类型可换、可扩。
    """

    __tablename__ = "plan_nodes"
    __table_args__ = (
        UniqueConstraint("plan_id", "node_uid", name="uq_plan_node_uid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[str] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), index=True
    )
    node_uid: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200), default="")
    type_key: Mapped[str] = mapped_column(String(64), default="agent.task")
    # 角色是「位置」：类型只决定端口与配置，角色决定判据、证据与任务槽。
    # 空值 = 跟随 type_key 的默认角色（老库由 db/base.py 补列，读取时兜底）。
    role_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    x: Mapped[float | None] = mapped_column(Float, nullable=True)
    y: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlanEdge(Base):
    """计划里的「连线」：节点之间的控制流语义。

    编排不是流水线，一条边就说明一种流转：
    - ``flow``     顺序推进（默认）
    - ``parallel`` 扇出到并行兄弟节点（同一波次）
    - ``join``     汇聚，等所有上游完成
    - ``rework``   返工：下游判定 block 时打回上游重做
    - ``reject``   驳回：门/评审否掉，整段回到更早环节
    - ``approve``  放行：门通过后的加速边
    ``condition`` 记录触发条件（如 ``verdict == block``），供画布与引擎解释。
    """

    __tablename__ = "plan_edges"
    __table_args__ = (
        UniqueConstraint("plan_id", "from_node", "to_node", "kind", name="uq_plan_edge"),
        Index("ix_plan_edge_plan", "plan_id", "from_node"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[str] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), index=True
    )
    from_node: Mapped[str] = mapped_column(String(40), default="")
    to_node: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(20), default="flow")
    label: Mapped[str] = mapped_column(String(40), default="")
    condition: Mapped[str] = mapped_column(String(200), default="")
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TeamConfig(Base):
    """Change Team Configuration：一次编排里「谁、用哪个模型、拿多少资源」。

    团队配置与计划解耦：``plan_id`` 为空表示可复用的团队模板；
    绑定到计划后，角色实例（RoleAssignment）按 node_uid 落到具体节点上。
    """

    __tablename__ = "team_configs"

    id: Mapped[str] = mapped_column(String(24), primary_key=True, default=new_run_id)
    name: Mapped[str] = mapped_column(String(160), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    plan_id: Mapped[str | None] = mapped_column(
        ForeignKey("plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    strategy: Mapped[str] = mapped_column(String(40), default="heterogeneous")
    # 计划级默认模型：没有逐节点覆盖的节点都继承它；族默认（judge/exec/plan）可再细分一层。
    default_model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    default_fallback_model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    # {"judge": {"model_id": 1, "fallback_model_id": 2}, "exec": {...}}
    family_defaults_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class RoleAssignment(Base):
    """角色实例：节点上的一次「人/模型/资源」分配。

    异构模型防御（Heterogeneous Defense）靠这张表落地：
    同一族（尤其 judge/QA）的节点故意绑定不同供应商/不同模型，
    避免单模型盲区被同源评审放大。
    """

    __tablename__ = "role_assignments"
    __table_args__ = (
        UniqueConstraint("team_id", "node_uid", name="uq_team_node"),
        Index("ix_role_assignment_team", "team_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    team_id: Mapped[str] = mapped_column(
        ForeignKey("team_configs.id", ondelete="CASCADE"), index=True
    )
    node_uid: Mapped[str] = mapped_column(String(40), default="")
    node_name: Mapped[str] = mapped_column(String(200), default="")
    role_key: Mapped[str] = mapped_column(String(40), default="")
    type_key: Mapped[str] = mapped_column(String(64), default="")
    family: Mapped[str] = mapped_column(String(20), default="exec")
    model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    fallback_model_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_entries.id", ondelete="SET NULL"), nullable=True
    )
    concurrency: Mapped[int] = mapped_column(Integer, default=1)
    timeout_s: Mapped[int] = mapped_column(Integer, default=900)
    budget_tokens: Mapped[int] = mapped_column(Integer, default=0)
    temperature: Mapped[float] = mapped_column(Float, default=0.4)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    # True = 人工逐节点覆盖：策略重排（instantiate/restrategize）永不改写这些行。
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class PlanTask(Base):
    __tablename__ = "plan_tasks"
    __table_args__ = (UniqueConstraint("plan_id", "task_uid", name="uq_plan_task_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[str] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), index=True
    )
    task_uid: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    deps_json: Mapped[list] = mapped_column(JSON, default=list)
    design_section: Mapped[str | None] = mapped_column(String(200), nullable=True)
    acceptance_json: Mapped[list] = mapped_column(JSON, default=list)
    role_key: Mapped[str] = mapped_column(String(40), default="dev")
    node_key: Mapped[str] = mapped_column(String(16), default="dev")
    # 任务挂在哪个节点下（plan_nodes.node_uid）；空 = 未分组。
    node_uid: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    effort: Mapped[str] = mapped_column(String(10), default="M")
    priority: Mapped[str] = mapped_column(String(10), default="P1")
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    # 任务内容的当前版本号：每次内容变更 +1，历史内容存在 PlanTaskVersion。
    # version 是「第几版」的序号，唯一键与排序都用它；三段式版本用于展示（v1.0.0）。
    version: Mapped[int] = mapped_column(Integer, default=1)
    major: Mapped[int] = mapped_column(Integer, default=1)
    minor: Mapped[int] = mapped_column(Integer, default=0)
    patch: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlanTaskVersion(Base):
    """任务内容的一个历史版本。

    任务会随迭代演进（改标题、改描述、改验收、改依赖），每一版都留档，
    这样前端能在任务行上显示 ``v7`` 并展开查看历史 —— 版本属于任务内容，
    与计划级快照（PlanSnapshot）不是一回事：快照是「整张图被冻结一次」，
    这里是「这一条任务被改过几次」。
    """

    __tablename__ = "plan_task_versions"
    __table_args__ = (
        UniqueConstraint("task_id", "version", name="uq_plan_task_version"),
        Index("ix_plan_task_versions_plan", "plan_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[str] = mapped_column(String(24), index=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("plan_tasks.id", ondelete="CASCADE"), index=True
    )
    task_uid: Mapped[str] = mapped_column(String(40))
    version: Mapped[int] = mapped_column(Integer, default=1)
    major: Mapped[int] = mapped_column(Integer, default=1)
    minor: Mapped[int] = mapped_column(Integer, default=0)
    patch: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    deps_json: Mapped[list] = mapped_column(JSON, default=list)
    design_section: Mapped[str | None] = mapped_column(String(200), nullable=True)
    acceptance_json: Mapped[list] = mapped_column(JSON, default=list)
    role_key: Mapped[str] = mapped_column(String(40), default="dev")
    node_key: Mapped[str] = mapped_column(String(16), default="dev")
    effort: Mapped[str] = mapped_column(String(10), default="M")
    priority: Mapped[str] = mapped_column(String(10), default="P1")
    created_by: Mapped[str] = mapped_column(String(20), default="user")
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlanSnapshot(Base):
    __tablename__ = "plan_snapshots"
    __table_args__ = (UniqueConstraint("plan_id", "version", name="uq_plan_snapshot_ver"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[str] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    tasks_json: Mapped[list] = mapped_column(JSON, default=list)
    dag_json: Mapped[dict] = mapped_column(JSON, default=dict)
    waves_json: Mapped[dict] = mapped_column(JSON, default=dict)
    critical_path_json: Mapped[list] = mapped_column(JSON, default=list)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    coverage_json: Mapped[dict] = mapped_column(JSON, default=dict)
    validation_json: Mapped[dict] = mapped_column(JSON, default=dict)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=False)
    definition_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Memory(Base):
    __tablename__ = "memories"
    __table_args__ = (Index("ix_memory_scope", "scope_type", "scope_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(20))  # session/agent/project/global
    scope_id: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(20), default="episodic")  # semantic/episodic/procedural
    subject: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    source_event: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- 组会（meeting）
# 独立域：不进入 Run 的 DAG，结束时通过 discussion 工件交给现有人工门。
# 状态只由「结构化补丁」确定性推进，模型文本不直接写状态，保证仪表盘可核对。


class Meeting(Base):
    __tablename__ = "meetings"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    idea_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft/running/paused/finished/failed
    stage: Mapped[str] = mapped_column(String(30), default="opening")  # opening/explore/debate/converge/closed
    preset: Mapped[str] = mapped_column(String(40), default="standard")
    mode: Mapped[str] = mapped_column(String(20), default="hybrid")  # hybrid/rr/host
    max_turns: Mapped[int] = mapped_column(Integer, default=16)
    turns_used: Mapped[int] = mapped_column(Integer, default=0)
    host_every: Mapped[int] = mapped_column(Integer, default=3)
    budget_tokens: Mapped[int] = mapped_column(Integer, default=300000)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    single_step: Mapped[bool] = mapped_column(Boolean, default=False)
    pending_speaker: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_speaker: Mapped[str | None] = mapped_column(String(80), nullable=True)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    state_seq: Mapped[int] = mapped_column(Integer, default=0)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    run_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MeetingParticipant(Base):
    __tablename__ = "meeting_participants"
    __table_args__ = (UniqueConstraint("meeting_id", "seat", name="uq_meeting_seat"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    role_key: Mapped[str] = mapped_column(String(80))
    display_name: Mapped[str] = mapped_column(String(120), default="")
    seat: Mapped[int] = mapped_column(Integer, default=1)
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    persona: Mapped[str] = mapped_column(Text, default="")  # 人写的一句立场说明，接入提示词
    is_host: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active/left
    speak_count: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MeetingMessage(Base):
    __tablename__ = "meeting_messages"
    __table_args__ = (UniqueConstraint("meeting_id", "seq", name="uq_meeting_msg_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer, default=1)
    turn: Mapped[int] = mapped_column(Integer, default=1)
    speaker_type: Mapped[str] = mapped_column(String(20), default="agent")  # agent/human/host/system
    role_key: Mapped[str] = mapped_column(String(80), default="")
    speaker_name: Mapped[str] = mapped_column(String(120), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    raw_output: Mapped[str] = mapped_column(Text, default="")
    structured_json: Mapped[dict] = mapped_column(JSON, default=dict)
    structured_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    addresses_json: Mapped[list] = mapped_column(JSON, default=list)
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_name: Mapped[str] = mapped_column(String(120), default="")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    temperature: Mapped[float] = mapped_column(Float, default=0.4)
    prompt_json: Mapped[dict] = mapped_column(JSON, default=dict)
    prompt_tokens_est: Mapped[int] = mapped_column(Integer, default=0)
    context_notes_json: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    edited_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MeetingEvent(Base):
    __tablename__ = "meeting_events"
    __table_args__ = (
        UniqueConstraint("meeting_id", "seq", name="uq_meeting_evt_seq"),
        Index("ix_meeting_evt", "meeting_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(String(24), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    type: Mapped[str] = mapped_column(String(60), default="")
    message_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)


class MeetingSnapshot(Base):
    __tablename__ = "meeting_snapshots"
    __table_args__ = (UniqueConstraint("meeting_id", "seq", name="uq_meeting_snap_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(String(24), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    turn: Mapped[int] = mapped_column(Integer, default=0)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
