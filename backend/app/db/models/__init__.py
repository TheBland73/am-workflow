"""ORM 声明表（按域拆分；本文件只做重导出，保持 `from app.db.models import X` 不变）。

拆分前是单个 718 行模块，30 张表挤在一起。真实定义在同目录的各域模块里。
"""

from __future__ import annotations

from app.db.base import Base
from app.db.models._helpers import new_run_id, utcnow
from app.db.models.changelog import ChangeLog
from app.db.models.files import FileWrite
from app.db.models.manifests import (
    Manifest,
)
from app.db.models.meetings import (
    MEETING_ABANDONED,
    MEETING_ACTIVE,
    MEETING_COMPLETED,
    MEETING_SUSPENDED,
    MEETING_WAITING_REWORK,
    DecisionPoint,
    Meeting,
    MeetingIntervention,
    MeetingParticipant,
    MeetingTurn,
)
from app.db.models.memory import (
    Conversation,
    ConversationMessage,
    Memory,
)
from app.db.models.plan_tasks import (
    PlanSnapshot,
    PlanTask,
    PlanTaskVersion,
)
from app.db.models.plans import (
    Plan,
    PlanEdge,
    PlanGraph,
    PlanNode,
)
from app.db.models.providers import (
    ModelEntry,
    ProviderConfig,
)
from app.db.models.runs import (
    Artifact,
    Event,
    Gate,
    Message,
    Node,
    NodeAttempt,
    Run,
    Task,
)
from app.db.models.settings import (
    AppSetting,
)
from app.db.models.team import (
    RoleAssignment,
    TeamConfig,
)
from app.db.models.templates import (
    AgentTemplate,
    NodeType,
    Workflow,
)

__all__ = [
    "MEETING_ABANDONED",
    "MEETING_ACTIVE",
    "MEETING_COMPLETED",
    "MEETING_SUSPENDED",
    "MEETING_WAITING_REWORK",
    "AgentTemplate",
    "AppSetting",
    "Artifact",
    "Base",
    "ChangeLog",
    "Conversation",
    "ConversationMessage",
    "DecisionPoint",
    "Event",
    "FileWrite",
    "Gate",
    "Manifest",
    "Meeting",
    "MeetingIntervention",
    "MeetingParticipant",
    "MeetingTurn",
    "Memory",
    "Message",
    "ModelEntry",
    "Node",
    "NodeAttempt",
    "NodeType",
    "Plan",
    "PlanEdge",
    "PlanGraph",
    "PlanNode",
    "PlanSnapshot",
    "PlanTask",
    "PlanTaskVersion",
    "ProviderConfig",
    "RoleAssignment",
    "Run",
    "Task",
    "TeamConfig",
    "Workflow",
    "new_run_id",
    "utcnow",
]
