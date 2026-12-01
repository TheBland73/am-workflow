"""LegacyHarness：把现有 ``app.engine`` 包装成 Harness 契约。

它不是重构，是**适配层**——目的只有一个：证明 ``Harness`` 这个接口
能装下现在的实现（字段一一对应、语义没有丢失）。

所以它刻意做得很薄：
- 不复制业务逻辑
- 不改变行为（异常分类、summary 文案都原样透传）
- 不引入新依赖

它的存在让后续三个方向可以并行：
1. domains 层按契约写用例，不必等新内核
2. LangGraphHarness 可以照着同一个契约实现，二者可 A/B 对比
3. 删除旧内核时，删的是这一个文件 + app/engine，而不是全仓
"""

from __future__ import annotations

import importlib
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from am_contracts import (
    GateDecision,
    HarnessError,
    NodeInvocation,
    NodeResult,
    NodeStatus,
    ReasonCode,
    RecoveryReport,
)

__all__ = ["LegacyHarness"]

# classify_failure 返回的旧分类 -> 新枚举。旧分类是自由字符串，这里做防御式映射。
_REASON_MAP: dict[str, ReasonCode] = {
    "timeout": ReasonCode.ENV_ERROR,
    "provider": ReasonCode.MODEL_ERROR,
    "model": ReasonCode.MODEL_ERROR,
    "tool": ReasonCode.TOOL_ERROR,
    "verify": ReasonCode.TEST_FAILURE,
    "budget": ReasonCode.BUDGET_EXCEEDED,
    "cancelled": ReasonCode.CANCELLED,
}


def _find_backend_root() -> Path | None:
    """向上找 ``backend/app/main.py``，避免硬编码仓库根。

    用 `main.py` 而不是某个实现文件做标记：实现会被拆分、改名（`runners.py`
    已拆成 `runners/` 包），应用入口不会。
    """
    for parent in Path(__file__).resolve().parents:
        if (parent / "backend" / "app" / "main.py").is_file():
            return parent / "backend"
    return None


@dataclass(frozen=True, slots=True)
class _FallbackContext:
    """backend 不可导入时的等价替身（仅用于类型占位，不用于真实执行）。"""

    run_id: str = ""
    node_id: int = 0
    node_key: str = ""
    type: str = ""
    name: str = ""
    phase: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    assignee: dict[str, Any] = field(default_factory=dict)
    attempt_id: int = 0
    attempt_no: int = 1
    feedback: str | None = None
    idea: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    type_key: str = ""


class LegacyHarness:
    """现有编排器的适配实现。"""

    name = "legacy"

    def __init__(self) -> None:
        self._runners: Any = None

    # -- 惰性导入：不让 import am_harness 就把整个 backend 拖进来 ----------
    def _load(self) -> Any:
        if self._runners is not None:
            return self._runners
        backend = _find_backend_root()
        if backend is None:
            raise HarnessError(
                "找不到 backend/app/main.py；LegacyHarness 需要旧内核在位。"
            )
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))
        # 旧内核是运行时才进 sys.path 的，静态 import 既让 mypy 找不到（backend 不在
        # 我的根目录里），也会让 `import am_harness` 顺带拖起整个 backend。用 importlib。
        runners = importlib.import_module("app.engine.runners")

        self._runners = runners
        return runners

    @staticmethod
    def _to_context(call: NodeInvocation, ctx_cls: Any) -> Any:
        return ctx_cls(
            run_id=call.run_id,
            node_id=call.node_id,
            node_key=call.node_key,
            type=call.type,
            name=call.name,
            phase=call.phase,
            config=dict(call.config),
            assignee=dict(call.assignee),
            attempt_id=call.attempt_id,
            attempt_no=call.attempt_no,
            feedback=call.feedback,
            idea=call.idea,
            extra=dict(call.extra),
            type_key=call.type_key,
        )

    async def execute(self, call: NodeInvocation) -> NodeResult:
        started = time.perf_counter()
        runners = self._load()
        ctx_cls = getattr(runners, "NodeContext", _FallbackContext)
        ctx = self._to_context(call, ctx_cls)

        try:
            out = await runners.execute_node(ctx)
        except Exception as exc:
            kind, _retryable = runners.classify_failure(exc)
            return NodeResult(
                status=NodeStatus.FAILED,
                error=f"{type(exc).__name__}: {exc}",
                reason_code=_REASON_MAP.get(str(kind).lower(), ReasonCode.UNKNOWN),
                elapsed_s=time.perf_counter() - started,
            )

        payload = out if isinstance(out, dict) else {}
        return NodeResult(
            status=NodeStatus.DONE,
            summary=str(payload.get("summary", "")),
            artifact_kind=payload.get("artifact"),
            elapsed_s=time.perf_counter() - started,
        )

    async def resume(self, run_id: str, decision: GateDecision) -> None:
        raise HarnessError(
            "LegacyHarness.resume 尚未接管：门的审批目前仍在 "
            "backend/app/engine/gates.py。这是 P4 的收口点，"
            "迁移前请继续走既有 /gates 路由。"
        )

    async def recover(self, run_id: str | None = None) -> RecoveryReport:
        return RecoveryReport(
            notes=(
                "恢复由 backend/app/main.py 启动流程执行（recover()），"
                "LegacyHarness 不重复实现，避免双写。",
            )
        )
