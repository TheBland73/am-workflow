"""AM-Workflow 跨模块契约。

这个包只有两样东西：**冻结的数据结构** 与 **协议（Protocol）**。
它不导入任何实现、不碰数据库、不调模型、不认识框架。

存在的理由：让 domains / harness / interfaces 三方可以并行开发，
彼此只依赖这里的类型，而不是彼此的代码。
"""

from am_contracts.documents import DocOp, DocPatchError, Document, Segment
from am_contracts.events import Decision, Event, EventType
from am_contracts.harness import (
    GateDecision,
    GraphSpec,
    Harness,
    HarnessError,
    NodeInvocation,
    NodeResult,
    NodeStatus,
    ReasonCode,
    RecoveryReport,
    RunSpec,
)
from am_contracts.versions import Manifest, Snapshot, content_hash, file_hash

__all__ = [
    "DocOp",
    "DocPatchError",
    "Document",
    "Segment",
    "Decision",
    "Event",
    "EventType",
    "GateDecision",
    "GraphSpec",
    "Harness",
    "HarnessError",
    "NodeInvocation",
    "NodeResult",
    "NodeStatus",
    "ReasonCode",
    "RecoveryReport",
    "RunSpec",
    "Manifest",
    "Snapshot",
    "content_hash",
    "file_hash",
]
