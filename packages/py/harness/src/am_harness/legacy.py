"""LegacyHarness：把现有 ``app.engine`` 包装成 Harness 契约。

**状态：已冻结（P0-1 S3）**。缺省内核已是 ``langgraph``，本实现只有显式
``AM_KERNEL=legacy`` 才能选中，且每进程会打一条 warning。它将在 P1-3 与
``backend/app/engine/runners/``、``orchestrator/`` 一起删除——不要在这里加功能，
也不要为了让它「也支持」某个新能力去改它：那条路会让冻结层变成第二个真相。

它不是重构，是**适配层**——目的只有一个：证明 ``Harness`` 这个接口
能装下现在的实现（字段一一对应、语义没有丢失）。

所以它刻意做得很薄：
- 不复制业务逻辑
- 不改变行为（异常分类、summary 文案都原样透传）
- 不引入新依赖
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
        """把人工裁决交给旧内核的门流程（``Orchestrator.decide_gate``）。

        只做三件事：校验门属于这个 run、把 ``GateDecision`` 翻成旧内核的关键字参数、
        把旧内核的 ``GateError`` 翻译成 ``HarnessError``。裁决之后的重排、级联重置、
        ``gate_decided`` 事件都由旧内核自己做完——契约约束 3 说的是
        ``resume`` 不承担重算，不是"resume 什么都不做"。
        """
        orch = self._load_orchestrator()
        gates = importlib.import_module("app.engine.gates")
        gate = gates.get_gate(decision.gate_id)
        if gate is None:
            raise HarnessError(f"门不存在：gate_id={decision.gate_id}")
        if gate.get("run_id") != run_id:
            raise HarnessError(
                f"门 {decision.gate_id} 属于 run {gate.get('run_id')}，"
                f"与调用方给的 {run_id} 不一致"
            )

        if decision.edited_body and not decision.artifact_kind:
            raise HarnessError(
                "edited_body 必须同时给 artifact_kind：旧内核按 kind 找版本链，"
                "只给正文无法决定写成哪个工件"
            )

        action = decision.action
        if action == "edit_and_approve":
            # 旧内核用「approve + artifact_body/artifact_kind」表达"改完再通过"
            action = "approve"
        elif action == "delegate":
            # 委托是 API 层的编排（写 checkpoint_decided、改 decided_by、再 kick），
            # 不属于门的裁决语义；交给调用方走 /gates/{id}/delegate。
            raise HarnessError("delegate 不是门的裁决语义，请走 POST /api/gates/{id}/delegate")

        try:
            await orch.orchestrator.decide_gate(
                gate_id=decision.gate_id,
                action=action,
                feedback=decision.feedback,
                target_node=decision.target_node,
                # 谁按的：契约里没有 actor 字段，用 harness 前缀标清来源，
                # 免得审计链上把它误记成"人在 UI 上点的"。
                decided_by="harness",
                artifact_body=decision.edited_body,
                artifact_kind=decision.artifact_kind,
            )
        except Exception as exc:  # 旧内核的 GateError 不在此进程可见（backend 不是本包的依赖）
            raise HarnessError(f"门裁决失败：{type(exc).__name__}: {exc}") from exc

    def _load_orchestrator(self) -> Any:
        """按需取旧内核的 orchestrator 模块；每次都重新 import，测试打桩才看得见。"""
        self._load()
        orch = importlib.import_module("app.engine.orchestrator")
        if getattr(orch, "orchestrator", None) is None:
            raise HarnessError("app.engine.orchestrator 里没有 orchestrator 单例")
        return orch

    async def recover(self, run_id: str | None = None) -> RecoveryReport:
        """不委托：启动恢复由 ``backend/app/main.py`` 的 lifespan 做一次。

        原因是不重复写——``Orchestrator.recover()`` 会把 running 的 attempt 判失败、
        把 running 的节点打回 pending。若 harness 在服务运行中再调一次，会把**正在跑**
        的尝试误判成"进程重启遗留"。所以这里只报事实，不做事。
        """
        return RecoveryReport(
            notes=(
                "恢复由 backend/app/main.py 启动流程执行（lifespan 里的 orchestrator.recover()），"
                "LegacyHarness.resume 接管的是门的裁决，不承担恢复。",
                f"调用参数 run_id={run_id!r}：旧内核的恢复是全局扫描，不支持单 run 粒度。",
            )
        )
