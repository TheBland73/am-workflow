"""事件契约：SSE 与决策记录共用一套结构。

两件事必须分开，否则观测层永远说不清「为什么」：
- ``Event``     ：发生了什么（状态迁移、token、门等待）
- ``Decision``  ：为什么（谁在什么依据下做了 retry / invalidate / escalate）

事件是**事实**，决策是**理由**。混在一张表里，前端只能做时间线，
做不出「这个节点为什么重跑」。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

__all__ = ["Decision", "Event", "EventType"]


class EventType(StrEnum):
    """与现有 SSE 事件名保持一致，新增只允许追加。"""

    RUN_CREATED = "run_created"
    RUN_STATUS = "run_status"
    NODE_STATUS = "node_status"
    NODE_TOKEN = "node_token"
    NODE_RETRY_SCHEDULED = "node_retry_scheduled"
    GATE_PENDING = "gate_pending"
    GATE_RESOLVED = "gate_resolved"
    ARTIFACT_WRITTEN = "artifact_written"
    MEETING_TURN = "meeting_turn"
    DECISION = "decision"
    RUN_FINISHED = "run_finished"


@dataclass(frozen=True, slots=True)
class Event:
    """一条 SSE 事件。``seq`` 在 run 内单调递增，用于 Last-Event-ID 补发。"""

    run_id: str
    seq: int
    type: EventType
    payload: Mapping[str, Any] = field(default_factory=dict)
    at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    """一条决策记录。``reason_code`` 必须取自枚举，才能被统计与自动决策消费。"""

    run_id: str
    node_key: str
    actor: str  # planner | gate | judge | human | harness
    action: str  # retry | invalidate | escalate | skip | reject | resume
    reason_code: str
    detail: str = ""
    inputs: Mapping[str, str] = field(default_factory=dict)
    at: datetime | None = None
