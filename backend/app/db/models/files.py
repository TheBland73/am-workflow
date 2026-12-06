"""文件写入台账：谁写的、什么时候、多大、什么 sha256（ADR-0008）。

为什么不加 `run_id` 外键：台账记的是**磁盘状态**，不是运行的从属物。run 删掉之后，
「这个文件曾经由谁写过、后来被人删了」仍然要能回答；挂上 CASCADE 就等于把审计线一起删了。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._helpers import utcnow


class FileWrite(Base):
    """一个磁盘文件一行（按 `path` 唯一），只记最后一次写入的状态。"""

    __tablename__ = "file_writes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 相对 `settings.base_dir` 的路径；不在仓库内的文件存绝对路径。
    path: Mapped[str] = mapped_column(String(500), unique=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: 真正落盘的次数（内容没变时的重复写入不计）。
    writes: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    #: 调用方模块名；None = 未声明，读的人自己判断可信度。
    written_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: ok / missing / drifted / untracked —— 由 `writer.verify()` 回填。
    reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    first_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
