"""LangGraphHarness：用 LangGraph 承载「一次节点尝试」，并让门挂起走 ``interrupt()``。

设计约束（来自 docs/adr/0002-harness-boundary.md）
--------------------------------------------------
1. **逐节点执行，不接管调度**：``execute`` 只负责跑一次尝试；依赖就绪、并发闸、退避
   仍在 ``backend/app/engine/orchestrator/`` 里。整图接管是 W5 第 5 步的事，需要
   ``RunSpec`` 编排器，届时这个类只换内部实现、契约不变。
2. **interrupt 之前不许有副作用**：LangGraph 恢复时会把节点从函数开头重跑一遍，
   所以门节点里先 ``interrupt()`` 拿裁决，再做任何写操作。
3. **checkpoint 不是工件版本链**：``MemorySaver`` / ``AsyncSqliteSaver`` 只存执行
   进度；工件正文与版本仍归 ``artifacts/``。换持久化只换存储，不搬工件。
4. **可选依赖**：``langgraph``（以及可选的 ``langgraph-checkpoint-sqlite``）不在
   ``backend/requirements.txt`` 里，通过 ``importlib`` 惰性导入；缺包时构造即抛
   ``HarnessError`` 并给出安装提示，这样 ``packages/py`` 的 ruff / mypy 不依赖它。
5. **检查点连接按调用开关**：``AsyncSqliteSaver`` 在构造时抓当前事件循环，``aiosqlite``
   的连接跨 ``asyncio.run`` 复用会在已关闭的循环上炸。所以 ``checkpoint_path`` 模式下
   每次 ``execute`` / ``resume`` 都在**当前循环内**开连接（``from_conn_string``）、
   跑完即关；图不缓存、按调用重编译。代价是每节点一次 sqlite 连接，收益是它能被
   任何调用方安全使用（包括在同步编排器里逐次 ``asyncio.run``）。
6. **待决门索引仍在进程内**：``checkpoints`` 表存执行进度，``_pending_store`` 存
   「哪个 run 的哪个尝试在等裁决」。后者重启即丢，所以进程重启后要重新挂起才能
   ``resume``；把 pending 从 sqlite 反查出来需要门 ID 之外的业务字段，留给接线步骤。

线程编号：``f"{run_id}:{node_key}:{attempt_no}"``。一个尝试一个线程，重入同一次
尝试会命中同一 checkpoint（不丢已跑进度；但带输入重入时 LangGraph 会从 START 再走
一遍，与 ``MemorySaver`` 行为一致，去重仍归调度器）。
"""

from __future__ import annotations

import importlib
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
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


def _import(module: str, *, hint: str = "uv pip install langgraph") -> Any:
    """惰性导入 LangGraph 的子模块。

    用 importlib 而不是 ``import x``：``packages/py`` 走 mypy strict，LangGraph 没有
    type stub，静态导入会被判「找不到实现」；同时这保证没装 langgraph 时本模块仍可导入。
    """
    try:
        return importlib.import_module(module)
    except ImportError as exc:  # pragma: no cover - 依赖缺失才会走到
        raise HarnessError(
            f"LangGraphHarness 需要 {module}（可选依赖）：{hint}。"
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
    """LangGraph 版执行内核（逐节点；门挂起用 interrupt/resume）。

    ``checkpoint_path`` 给了就把执行进度落到该 SQLite 文件（``AsyncSqliteSaver``），
    不给则保持进程内 ``MemorySaver``。``checkpointer=`` 显式传入时优先用它，
    此时 ``checkpoint_path`` 只用来决定「图是否缓存」（给了就不缓存，免得连接生命周期
    与图实例绑死）。
    """

    name = "langgraph"

    node_impl: NodeImpl | None = None
    checkpoint_path: str | None = None
    checkpointer: Any = None
    _pending_store: dict[str, _Pending] = field(default_factory=dict, repr=False)
    _graphs: dict[str, Any] = field(default_factory=dict, repr=False)
    _current: NodeInvocation | None = field(default=None, repr=False)
    _graph_mod: Any = field(default=None, repr=False)
    _types_mod: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._graph_mod = _import("langgraph.graph")
        self._types_mod = _import("langgraph.types")
        if self.checkpointer is not None:
            return
        if self.checkpoint_path is None:
            memory_mod = _import("langgraph.checkpoint.memory")
            self.checkpointer = memory_mod.MemorySaver()
            return
        # 构造期就验证可选依赖，缺包按缺 langgraph 同样处理（registry 灰度据此回落）。
        _import(
            "langgraph.checkpoint.sqlite.aio",
            hint="uv pip install langgraph-checkpoint-sqlite",
        )

    # ---------------------------------------------------------------- 公开面

    async def execute(self, call: NodeInvocation) -> NodeResult:
        async with self._saver() as checkpointer:
            app = self._app_for(call, checkpointer)
            config = self._config(call)
            out = await app.ainvoke({"gate_payload": self._gate_payload(call)}, config)
            return self._from_state(call, app, config, out)

    async def resume(self, run_id: str, decision: GateDecision) -> None:
        pending = self._pending_for(run_id)
        if pending is None:
            raise HarnessError(f"没有等待裁决的尝试：run_id={run_id}")
        command = self._types_mod.Command(resume=self._decision_payload(decision))
        app = pending.app
        if app is not None:
            out = await app.ainvoke(command, pending.config)
        else:
            # SQLite 模式：上次挂起的图绑在已关闭的连接上，按同一 thread_id 重编译再续跑。
            async with self._saver() as checkpointer:
                app = self._build(_is_gate(pending.call), checkpointer=checkpointer)
                out = await app.ainvoke(command, pending.config)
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
        if self.checkpoint_path is None:
            persistence = (
                "MemorySaver 只在进程内，重启即丢；持久化请给 checkpoint_path（AsyncSqliteSaver）。"
            )
        else:
            persistence = (
                f"检查点已落 SQLite（{self.checkpoint_path}），执行进度可跨重启；"
                "待决门索引 _pending_store 仍在进程内，重启后需重新挂起才能 resume。"
            )
        return RecoveryReport(
            runs_scanned=len(runs),
            gates_pending=len(pending),
            notes=(
                persistence,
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

    @asynccontextmanager
    async def _saver(self) -> AsyncIterator[Any]:
        """本次调用用的 checkpointer；SQLite 模式按调用开关（见模块 docstring 第 5 条）。"""
        if self.checkpointer is not None:
            yield self.checkpointer
            return
        path = self.checkpoint_path
        if path is None:  # pragma: no cover - __post_init__ 保证二者必有其一
            raise HarnessError("内部错误：既没有 checkpointer 也没有 checkpoint_path")
        mod = _import(
            "langgraph.checkpoint.sqlite.aio",
            hint="uv pip install langgraph-checkpoint-sqlite",
        )
        async with mod.AsyncSqliteSaver.from_conn_string(path) as saver:
            yield saver

    def _app_for(self, call: NodeInvocation, checkpointer: Any) -> Any:
        key = "gate" if _is_gate(call) else "plain"
        self._current = call
        if self.checkpoint_path is not None:
            # 连接随调用关，图不能跨调用复用（checkpointer 绑在连接上）。
            return self._build(key == "gate", checkpointer=checkpointer)
        app = self._graphs.get(key)
        if app is None:
            app = self._build(key == "gate", checkpointer=checkpointer)
            self._graphs[key] = app
        return app

    def _build(self, gate: bool, *, checkpointer: Any) -> Any:
        graph_mod = self._graph_mod
        builder = graph_mod.StateGraph(dict)
        builder.add_node("step", self._make_step(gate))
        builder.add_edge(graph_mod.START, "step")
        builder.add_edge("step", graph_mod.END)
        return builder.compile(checkpointer=checkpointer)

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
                call=call,
                # SQLite 模式的图绑在本次调用的连接上，连接已关；resume 时重编译。
                app=None if self.checkpoint_path is not None else app,
                config=config,
                payload=payload,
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
