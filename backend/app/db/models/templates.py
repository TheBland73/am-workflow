"""模板与节点类型种子（工作流定义表）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._helpers import utcnow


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
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)   # 简介、专长标签、会议角色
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
    # 类型级状态声明（P0-3 / ADR-0009 §3）：reads/writes/routes 都是状态 key 列表。
    reads_json: Mapped[list] = mapped_column(JSON, default=list)
    writes_json: Mapped[list] = mapped_column(JSON, default=list)
    routes_json: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(16), default="user")
    builtin_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    builtin_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
