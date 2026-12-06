"""计划与它的节点、边。"""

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
    # 图的编排口径：{"group_by": "type"|"section"}，画布「按类型/按章节」切换就写这里。
    graph_json: Mapped[dict] = mapped_column(JSON, default=dict)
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
    # 一句话说明这个位置要做什么；画布的就地编辑与详情面板共用。
    description: Mapped[str] = mapped_column(Text, default="")
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    # 实例级状态声明（P0-3 / ADR-0009 §3）：留空 = 跟随 type_key 的类型级声明；
    # 真源是 plan_graphs.document，这三列只是投影（老库由 db/base.py 补列）。
    reads_json: Mapped[list] = mapped_column(JSON, default=list)
    writes_json: Mapped[list] = mapped_column(JSON, default=list)
    routes_json: Mapped[list] = mapped_column(JSON, default=list)
    x: Mapped[float | None] = mapped_column(Float, nullable=True)
    y: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlanGraph(Base):
    """图的规范真相（P0-4 / `docs/adr/0007-图的唯一真相.md`）：一行一份计划。

    ``document`` 装规范化图（nodes/edges/options/layout，见 ``app.engine.graph_doc``），
    ``fingerprint`` 是它的稳定指纹。``plan_nodes`` / ``plan_edges`` 是这份 document 的
    **物化投影**，只由 ``graph_doc.save_document()`` 写。
    """

    __tablename__ = "plan_graphs"

    plan_id: Mapped[str] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), primary_key=True
    )
    document: Mapped[dict] = mapped_column(JSON, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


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
    # 编译托管的边：重编译时按新计划刷新/删除；用户手加的边 managed=False，永不动。
    managed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
