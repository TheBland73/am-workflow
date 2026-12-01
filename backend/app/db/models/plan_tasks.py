"""计划任务、它的版本链与快照。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._helpers import utcnow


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
