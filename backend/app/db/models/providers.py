"""供应商配置与模型条目。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models.defaults import utcnow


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

    models: Mapped[list[ModelEntry]] = relationship(
        back_populates="provider", cascade="all, delete-orphan"
    )


class ModelEntry(Base):
    __tablename__ = "model_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("provider_configs.id", ondelete="CASCADE"))
    model_name: Mapped[str] = mapped_column(String(160))
    # S18（03 R7）：模型接入位。http = 走供应商协议适配器；cli = 起本地 CLI 进程。
    kind: Mapped[str] = mapped_column(String(10), default="http")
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
