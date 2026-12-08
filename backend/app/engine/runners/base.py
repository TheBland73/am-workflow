"""执行基座：上下文、失败分类、教训与产物查询。"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field

from app.artifacts.store import (
    latest_artifact,
)
from app.engine.agent_loop import AgentExceededError
from app.engine.usage import BudgetExceededError
from app.llm.types import ProviderError
from app.memory.store import record_lesson


class NodeFailureError(RuntimeError):
    def __init__(self, message: str, *, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


# 旧名保留：`tests/` 与第三方调用点仍在用；下个版本删
NodeFailure = NodeFailureError


@dataclass
class NodeContext:
    """一次节点执行的上下文；与 RoleContext 互斥——node 管输入，role 管判据。"""
    run_id: str
    node_id: int
    node_key: str
    type: str
    name: str
    phase: str
    config: dict
    assignee: dict
    attempt_id: int
    attempt_no: int
    feedback: str | None = None
    idea: str = ""
    extra: dict = field(default_factory=dict)
    # 节点显式声明的类型键（node_types 表）。为空时按 type 走兼容表。
    type_key: str = ""


DEFAULT_INPUTS: dict[str, list[str]] = {
    "discussion": ["idea"],
    "proposal": ["idea", "discussion"],
    "review": ["proposal"],
    "requirement": ["proposal"],
    "design": ["requirement", "proposal"],
    "task": ["design"],
    "test": ["design"],
    "changelog": ["idea", "discussion", "proposal", "requirement", "design", "task"],
}


def classify_failure(exc: Exception) -> tuple[str, bool]:
    message = str(exc) or exc.__class__.__name__
    if isinstance(exc, BudgetExceededError):
        return message, True
    if isinstance(exc, ProviderError) and "尚未配置" in message:
        return message, True
    if isinstance(exc, NodeFailureError):
        return message, exc.fatal
    if isinstance(exc, AgentExceededError):
        return message, False
    return message, False


def lesson_for(ctx: NodeContext, message: str) -> None:
    role = (ctx.assignee or {}).get("role") or ctx.node_key
    # 经验卡写入失败不应影响主流程
    with contextlib.suppress(Exception):
        record_lesson(
            role_key=role, run_id=ctx.run_id, subject=f"{ctx.node_key} 失败经验",
            content=message[:600], created_by="orchestrator",
        )


def latest_artifact_info(run_id: str, kind: str) -> dict | None:
    return latest_artifact(run_id, kind)
