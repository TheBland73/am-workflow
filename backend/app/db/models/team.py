"""团队配置与角色分配。"""

from __future__ import annotations

from datetime import datetime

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
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._helpers import new_run_id, utcnow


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
