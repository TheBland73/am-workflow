"""变更日志表：计划侧与运行侧共用一张，按 `kind` 分域。

为什么不分两张表：同一次编排里「把节点从 A 换成 B」和「这次运行在 B 上失败」
在时间线上是相邻的两件事，分表以后前端要自己合并排序，排序键还不一致。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._helpers import utcnow


class ChangeLog(Base):
    """一条变更。`run_id` / `plan_id` 至少有一个：只有运行侧的记录带 run。"""

    __tablename__ = "change_logs"
    __table_args__ = (
        Index("ix_change_logs_run", "run_id", "id"),
        Index("ix_change_logs_plan", "plan_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("runs.id", ondelete="CASCADE"), nullable=True
    )
    plan_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("plans.id", ondelete="CASCADE"), nullable=True
    )
    # plan / node / gate / artifact / task / meeting / run
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # created / updated / compiled / committed / started / finished / failed / approved / rejected / retried / wrote
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
