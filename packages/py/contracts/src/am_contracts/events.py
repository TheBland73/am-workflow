"""事件契约：一个信封、一个订阅入口、可回放（D5 ｜ ADR-0010）。

三条硬约束，全部由这里的常量表达，后端与前端共用一套：

- **一个信封**：``{seq, type, node_id, ts, payload}``，两条主体（run / plan）同形；
- **一个订阅入口**：``subject`` + ``subject_id``，没有第二条通道、没有第二个 SSE 路由；
- **先落盘再推**：run 侧写 ``events`` 表、plan 侧写 jsonl，``seq`` 由主体内单调递增，
  客户端靠 ``Last-Event-ID`` / ``since`` 续传，断线后补发而不是丢帧。

token 的规矩（不落实时帧，落摘要块）：``node_token`` 只走内存、``seq`` 为 ``None``，
同一节点的下一条正式事件到达时把余量收成一条 ``node_token_summary``。
带 ``seq=None`` 的帧不带 ``id:`` 行，否则浏览器会把它当成游标。

事件是**事实**，决策是**理由**：``Decision`` 记录「为什么重跑」，``StreamEvent``
记录「发生了什么」。混在一张表里，前端只能做时间线，做不出因果。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

__all__ = [
    "Decision",
    "Event",
    "EventType",
    "StreamEvent",
    "Subject",
    "TERMINAL_EVENTS",
    "TOKEN_EVENT",
    "TOKEN_SUMMARY_EVENT",
    "namespace_of",
]


class Subject(StrEnum):
    """事件主体。加主体 = 加一个枚举值 + 一处存储后端，不加第二条通道。"""

    RUN = "run"
    PLAN = "plan"


class EventType(StrEnum):
    """线上真实的 type 字面量（与后端 emit 一字不差），按命名空间分组。

    命名空间只用于分类与筛选，**不改线上名字**：改了前端与脚本的兼容性，
    换不来任何能力。``namespace_of`` 从前缀推导，因此新增事件名必须沿用前缀。
    """

    # run.*
    RUN_CREATED = "run_created"
    RUN_RECOVERED = "run_recovered"
    RUN_ERROR = "run_error"
    RUN_STOPPED = "run_stopped"
    RUN_FINISHED = "run_finished"
    # node.*
    NODE_STARTED = "node_started"
    NODE_FINISHED = "node_finished"
    NODE_FAILED = "node_failed"
    NODE_SKIPPED = "node_skipped"
    NODE_REUSED = "node_reused"
    NODE_RESET = "node_reset"
    NODE_REROUTED = "node_rerouted"
    NODE_RETRIED = "node_retried"
    NODE_RETRY_SCHEDULED = "node_retry_scheduled"
    NODE_FEEDBACK_INJECTED = "node_feedback_injected"
    NODES_RESTORED = "nodes_restored"
    NODE_LOG = "node_log"
    NODE_TOOL_CALL = "node_tool_call"
    NODE_TOOL_RESULT = "node_tool_result"
    NODE_TOKEN = "node_token"
    NODE_TOKEN_SUMMARY = "node_token_summary"
    # phase.* — 图的阶段边界（六原语的阶段）
    PHASE_ENTERED = "phase_entered"
    # gate.*
    GATE_REQUESTED = "gate_requested"
    GATE_DECIDED = "gate_decided"
    # review.* — 评审类节点的判定，业务分支必须体现在图上
    REVIEW_BLOCKED = "review_blocked"
    REVIEW_REWORK = "review_rework"
    REPAIR_REQUESTED = "repair_requested"
    CHECKPOINT_DECIDED = "checkpoint_decided"
    ROLE_BLOCKED = "role_blocked"
    # artifact.*
    ARTIFACT_WRITTEN = "artifact_written"
    # plan.*
    PLAN_TOKEN = "plan_token"
    PLAN_GENERATED = "plan_generated"
    PLAN_FAILED = "plan_failed"


TOKEN_EVENT = EventType.NODE_TOKEN.value
TOKEN_SUMMARY_EVENT = EventType.NODE_TOKEN_SUMMARY.value

# 主体的终态：SSE 一旦读到其中一条就收尾，不必等超时。
TERMINAL_EVENTS: dict[Subject, frozenset[str]] = {
    Subject.RUN: frozenset({
        EventType.RUN_FINISHED.value,
        EventType.RUN_ERROR.value,
        EventType.RUN_STOPPED.value,
    }),
    Subject.PLAN: frozenset({
        EventType.PLAN_GENERATED.value,
        EventType.PLAN_FAILED.value,
    }),
}


def namespace_of(type_: str) -> str:
    """``node_token_summary`` → ``node``；认不出的前缀原样返回。"""
    head, _, _ = type_.partition("_")
    return head or type_


@dataclass(frozen=True, slots=True)
class StreamEvent:
    """线上信封。``seq`` 在主体内单调；``seq=None`` 表示只走内存的实时帧。"""

    type: str
    subject: Subject = Subject.RUN
    subject_id: str = ""
    seq: int | None = None
    node_id: int | None = None
    ts: datetime | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "type": self.type,
            "node_id": self.node_id,
            "ts": self.ts.isoformat() if self.ts else "",
            "payload": dict(self.payload),
        }


@dataclass(frozen=True, slots=True)
class Event:
    """兼容旧口径的单主体视图；新代码用 ``StreamEvent``。"""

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
