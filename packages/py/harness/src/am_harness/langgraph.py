"""LangGraphHarness：用 LangGraph 承载「一次节点尝试」，并让门挂起走 ``interrupt()``。

设计约束（来自 docs/adr/0002-harness-boundary.md）
--------------------------------------------------
1. **逐节点执行，不接管调度**：``execute`` 只负责跑一次尝试；依赖就绪、并发闸、退避
   仍在 ``backend/app/engine/orchestrator/`` 里。整图接管是 W5 第 5 步的事，需要
   ``RunSpec`` 编排器，届时这个类只换内部实现、契约不变。
2. **interrupt 之前不许有副作用**：LangGraph 恢复时会把节点从函数开头重跑一遍，
   所以门节点里先 ``interrupt()`` 拿裁决，再做任何写操作。
3. **checkpoint 不是工件版本链**：``MemorySaver`` 只存执行进度；工件正文与版本
   仍归 ``artifacts/``。将来换 ``AsyncSqliteSaver`` 也只换持久化，不搬工件。
4. **可选依赖**：``langgraph`` 不在 ``backend/requirements.txt`` 里，通过
   ``importlib`` 惰性导入；缺包时构造即抛 ``HarnessError`` 并给出安装提示，
   这样 ``packages/py`` 的 ruff / mypy 不依赖它。

线程编号：``f"{run_id}:{node_key}:{attempt_no}"``。一个尝试一个线程，重入同一次
尝试会命中同一 checkpoint（契约第 1 条要求 execute 幂等）。
"""

from __future__ import annotations

import importlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from am_contracts import (
    GateDecision,
    HarnessError,
    NodeInvocation,
    NodeResult,
    NodeStatus,
    RecoveryReport,
)

__all__ = ["LangGraphHarness"]

NodeImpl = Callable[[NodeInvocation], Awaitable[NodeResult]]

_GATE_TYPE_PREFIXES = ("human.", "gate.")


def _import(module: str) -> Any:
    """惰性导入 LangGraph 的子模块。

    用 importlib 而不是 ``import x``：``packages/py`` 走 mypy strict，LangGraph 没有
    type stub，静态导入会被判「找不到实现」；同时这保证没装 langgraph 时本模块仍可导入。
    """
    try:
        return importlib.import_module(module)
    except ImportError as exc:  # pragma: no cover - 依赖缺失才会走到
        raise HarnessError(
            "LangGraphHarness 需要 langgraph（可选依赖）："
            "uv pip install langgraph 或 pip install langgraph。"
            "CI 的 contracts job 不装它，harness 用例单独一个 job。"
        ) from exc


def _is_gate(call: NodeInvocation) -> bool:
    type_key = (call.type_key or "").strip()
    if type_key.startswith(_GATE_TYPE_PREFIXES):
        return True
    return bool(call.config.get("gate"))


@dataclass(slots=True)
class _Pending:
    """一次挂起：哪个尝试在等裁决，用的是哪个编译好的图。"""

    call: NodeInvocation
    app: Any
    config: dict[str, Any]
    payload: Mapping[str, Any]


@dataclass(slots=True)
class LangGraphHarness:
    """LangGraph 版执行内核（逐节点；门挂起用 interrupt/resume）。"""

    name = "langgraph"

    node_impl: NodeImpl | None = None
    checkpointer: Any = None
    _pending_store: dict[str, _Pending] = field(default_factory=dict, repr=False)
    _graphs: dict[str, Any] = field(default_factory=dict, repr=False)
    _current: NodeInvocation | None = field(default=None, repr=False)
    _graph_mod: Any = field(default=None, repr=False)
    _types_mod: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._graph_mod = _import("langgraph.graph")
        self._types_mod = _import("langgraph.types")
        if self.checkpointer is None:
            memory_mod = _import("langgraph.checkpoint.memory")
            self.checkpointer = memory_mod.MemorySaver()

    # ---------------------------------------------------------------- 公开面

    async def execute(self, call: NodeInvocation) -> NodeResult:
        app = self._app_for(call)
        config = self._config(call)
        out = await app.ainvoke({"gate_payload": self._gate_payload(call)}, config)
        return self._from_state(call, app, config, out)

    async def resume(self, run_id: str, decision: GateDecision) -> None:
        pending = self._pending_for(run_id)
        if pending is None:
            raise HarnessError(f"没有等待裁决的尝试：run_id={run_id}")
        command = self._types_mod.Command(resume=self._decision_payload(decision))
        out = await pending.app.ainvoke(command, pending.config)
        result = self._result_of(out)
        if result is None:
            raise HarnessError(f"恢复后仍未产出结果：run_id={run_id} gate_id={decision.gate_id}")
        self._pending_store.pop(self._thread_id(pending.call), None)

    async def recover(self, run_id: str | None = None) -> RecoveryReport:
        pending = [
            item
            for item in self._pending_store.values()
            if run_id is None or item.call.run_id == run_id
        ]
        runs = {item.call.run_id for item in pending}
        return RecoveryReport(
            runs_scanned=len(runs),
            gates_pending=len(pending),
            notes=(
                "MemorySaver 只在进程内，重启即丢；持久化要换 AsyncSqliteSaver（W5 第 5 步）。",
                "本类不接管调度：依赖就绪、并发、退避仍由 orchestrator 负责。",
            ),
        )

    # ---------------------------------------------------------------- 内部

    @staticmethod
    def _thread_id(call: NodeInvocation) -> str:
        return f"{call.run_id}:{call.node_key}:{call.attempt_no}"

    def _config(self, call: NodeInvocation) -> dict[str, Any]:
        return {"configurable": {"thread_id": self._thread_id(call)}}

    @staticmethod
    def _gate_payload(call: NodeInvocation) -> dict[str, Any] | None:
        if not _is_gate(call):
            return None
        return {
            "run_id": call.run_id,
            "node_key": call.node_key,
            "name": call.name,
            "attempt_no": call.attempt_no,
        }

    def _app_for(self, call: NodeInvocation) -> Any:
        key = "gate" if _is_gate(call) else "plain"
        app = self._graphs.get(key)
        if app is None:
            app = self._build(key, gate=key == "gate")
            self._graphs[key] = app
        self._current = call
        return app

    def _build(self, key: str, *, gate: bool) -> Any:
        graph_mod = self._graph_mod
        builder = graph_mod.StateGraph(dict)
        builder.add_node("step", self._make_step(gate))
        builder.add_edge(graph_mod.START, "step")
        builder.add_edge("step", graph_mod.END)
        _ = key  # 两份图各自独立编译，便于将来给门图加独立 retry_policy
        return builder.compile(checkpointer=self.checkpointer)

    def _make_step(self, gate: bool) -> Any:
        interrupt = self._types_mod.interrupt

        async def step(state: Mapping[str, Any]) -> dict[str, Any]:
            payload = state.get("gate_payload")
            if gate:
                # 必须在任何副作用之前挂起：恢复时本节点会从头重跑一次。
                decision = interrupt(payload)
                return {"decision": decision, "result": await self._run_node()}
            return {"result": await self._run_node()}

        return step

    async def _run_node(self) -> NodeResult:
        call = self._current
        if call is None:  # pragma: no cover - 只会在内部误用时发生
            raise HarnessError("内部错误：执行前没有设置当前尝试")
        if self.node_impl is None:
            raise HarnessError(
                "LangGraphHarness 还没接节点实现：构造时传 node_impl=（例如包一层 "
                "am_harness.legacy.LegacyHarness().execute）。"
            )
        result = await self.node_impl(call)
        if not isinstance(result, NodeResult):  # pragma: no cover - 防误用
            raise HarnessError(f"node_impl 必须返回 NodeResult，实际 {type(result).__name__}")
        return result

    def _from_state(
        self, call: NodeInvocation, app: Any, config: dict[str, Any], out: Mapping[str, Any]
    ) -> NodeResult:
        interrupts = out.get("__interrupt__") or ()
        if interrupts:
            payload: Mapping[str, Any] = {"gate": call.node_key}
            self._pending_store[self._thread_id(call)] = _Pending(
                call=call, app=app, config=config, payload=payload
            )
            return NodeResult(
                status=NodeStatus.WAITING_HUMAN,
                summary=f"等待人工裁决：{call.name or call.node_key}",
            )
        result = self._result_of(out)
        if result is None:
            raise HarnessError(f"节点没有产出结果：run_id={call.run_id} node_key={call.node_key}")
        return result

    @staticmethod
    def _result_of(out: Mapping[str, Any]) -> NodeResult | None:
        value = out.get("result")
        return value if isinstance(value, NodeResult) else None

    def _pending_for(self, run_id: str) -> _Pending | None:
        for item in reversed(list(self._pending_store.values())):
            if item.call.run_id == run_id:
                return item
        return None

    @staticmethod
    def _decision_payload(decision: GateDecision) -> dict[str, Any]:
        return {
            "gate_id": decision.gate_id,
            "action": decision.action,
            "feedback": decision.feedback,
            "target_node": decision.target_node,
            "edited_body": decision.edited_body,
            "artifact_kind": decision.artifact_kind,
        }
