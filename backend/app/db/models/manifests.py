"""Manifest 表：一次节点尝试的账本（ADR 0002）。

这张表是 `packages/py/contracts/src/am_contracts/versions.py` 里 `Manifest` 的
backend 持久化形态。backend 没有安装 am-contracts，所以字段在这里重写一遍，
一一对应关系如下：

    Manifest.run_id              -> run_id
    Manifest.node_key            -> node_key
    Manifest.attempt             -> attempt
    Manifest.inputs              -> inputs_hash（`input_fingerprint()` 的结果，
                                    即 artifact_kind -> 输入摘要的映射再取 content_hash）
    Manifest.outputs             -> outputs_hash（artifact_kind -> version 的摘要）
    Manifest.snapshot.uri        -> snapshot_uri
    Manifest.snapshot.rev        -> snapshot_rev
    Manifest.env_ref             -> env_ref
    Manifest.verdict             -> verdict
    Manifest.reason_code         -> reason_code
    Manifest.segments            -> segments_json（JSON 文本，seg_key -> body_hash）

`input_fingerprint()` 的算法留在契约层；backend 侧没有重算的职责，由调用方把已经
算好的 `inputs_hash` 传进来。除主键与 `created_at` 外全部可空——历史运行没有这些
值，回填不出来也不该让建表失败。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._helpers import utcnow


class Manifest(Base):
    """节点尝试账本。

    唯一键 `(run_id, node_key, attempt)` 保证一次尝试只有一行；写入侧按这个键做
    upsert，重复落账只更新内容、不新增行。
    """

    __tablename__ = "manifests"
    __table_args__ = (
        Index("uq_manifest_run_node_attempt", "run_id", "node_key", "attempt", unique=True),
        Index("ix_manifest_run_id", "run_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    node_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    inputs_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outputs_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    snapshot_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    snapshot_rev: Mapped[str | None] = mapped_column(String(120), nullable=True)
    env_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    segments_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
