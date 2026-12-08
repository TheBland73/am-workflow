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
6. **待决门索引落盘**：``checkpoints`` 表存执行进度，``harness_pending_gates``
   （``pending_store``，给 ``checkpoint_path`` 时默认同库）存「哪个 run 的哪个尝试
   在等裁决」。``_pending_store`` 降级为进程内缓存（编译好的图 + 最近一次挂起），
   ``resume`` 在缓存未命中时按 ``gate_id`` 回查落盘表，因此换进程也能续跑。
7. **gate_id 口径**：挂起 payload 里带 ``gate_id`` 就原样用；没有就用
   ``f"{run_id}:{node_key}:{attempt_no}"`` 作为稳定键，并写回 payload，后端可据此
   对上。续跑优先按 ``GateDecision.gate_id`` 查；该 run 只有一个待决门时允许按 run
   兜底（兼容后端仍传 DB 整型 id 的情况），多于一个则要求精确匹配。

线程编号：``f"{run_id}:{node_key}:{attempt_no}"``。一个尝试一个线程，重入同一次
尝试会命中同一 checkpoint（不丢已跑进度；但带输入重入时 LangGraph 会从 START 再走
一遍，与 ``MemorySaver`` 行为一致，去重仍归调度器）。
"""

from __future__ import annotations

import importlib
import json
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
from am_harness.pending_store import PendingRow, PendingStore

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
    gate_id: str


@dataclass(slots=True)
class LangGraphHarness:
    """LangGraph 版执行内核（逐节点；门挂起用 interrupt/resume）。

    ``checkpoint_path`` 给了就把执行进度落到该 SQLite 文件（``AsyncSqliteSaver``），
    不给则保持进程内 ``MemorySaver``。``checkpointer=`` 显式传入时优先用它，
    此时 ``checkpoint_path`` 只用来决定「图是否缓存」（给了就不缓存，免得连接生命周期
    与图实例绑死）。``pending_store`` 不给时，``checkpoint_path`` 有值就自动建一个
    指向同一文件的待决门表；两者都没有则只能用进程内缓存续跑。
    """

    name = "langgraph"

    node_impl: NodeImpl | None = None
    checkpoint_path: str | None = None
    checkpointer: Any = None
    pending_store: PendingStore | None = None
    _pending_store: dict[str, _Pending] = field(default_factory=dict, repr=False)
    _graphs: dict[str, Any] = field(default_factory=dict, repr=False)
    _current: NodeInvocation | None = field(default=None, repr=False)
    _graph_mod: Any = field(default=None, repr=False)
    _types_mod: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._graph_mod = _import("langgraph.graph")
        self._types_mod = _import("langgraph.types")
        if self.checkpointer is None:
            if self.checkpoint_path is None:
                memory_mod = _import("langgraph.checkpoint.memory")
                self.checkpointer = memory_mod.MemorySaver()
            else:
                # 构造期就验证可选依赖，缺包按缺 langgraph 同样处理（registry 灰度据此回落）。
                _import(
                    "langgraph.checkpoint.sqlite.aio",
                    hint="uv pip install langgraph-checkpoint-sqlite",
                )
        if self.pending_store is None and self.checkpoint_path is not None:
            self.pending_store = PendingStore(self.checkpoint_path)

    # ---------------------------------------------------------------- 公开面

    async def execute(self, call: NodeInvocation) -> NodeResult:
        async with self._saver() as checkpointer:
            app = self._app_for(call, checkpointer)
            config = self._config(call)
            out = await app.ainvoke({"gate_payload": self._gate_payload(call)}, config)
            return self._from_state(call, app, config, out)

    async def resume(self, run_id: str, decision: GateDecision) -> None:
        gate_id = str(decision.gate_id)
        pending = self._pending_for(run_id, gate_id)
        if pending is None:
            pending = self._load_pending(run_id, gate_id)
        if pending is None:
            raise HarnessError(
                f"没有等待裁决的门挂起记录：run_id={run_id} gate_id={gate_id}；"
                "待决门索引在 pending_store（默认与 checkpoint 同库的 "
                "harness_pending_gates 表），请确认挂起时已落盘且 gate_id 一致。"
            )
        self._current = pending.call
        command = self._types_mod.Command(resume=self._decision_payload(decision))
        app = pending.app
        if app is not None:
            out = await app.ainvoke(command, pending.config)
        else:
            # SQLite 模式：上次挂起的图绑在已关闭的连接上，按同一 thread_id 重编译再续跑。
            async with self._saver() as checkpointer:
                app = self._build(True, checkpointer=checkpointer)
                out = await app.ainvoke(command, pending.config)
        result = self._result_of(out)
        if result is None:
            raise HarnessError(f"恢复后仍未产出结果：run_id={run_id} gate_id={gate_id}")
        self._forget_pending(pending.gate_id)

    async def recover(self, run_id: str | None = None) -> RecoveryReport:
        if self.pending_store is not None:
            rows = self.pending_store.pending(run_id)
            runs = {row.run_id for row in rows}
            gates_pending = len(rows)
            persistence = (
                f"待决门已落 SQLite（{self.pending_store.path}），resume 可按 gate_id "
                "跨进程续跑；recover 只统计，不代为续跑。"
            )
        else:
            pending = [
                item
                for item in self._pending_store.values()
                if run_id is None or item.call.run_id == run_id
            ]
            runs = {item.call.run_id for item in pending}
            gates_pending = len(pending)
            persistence = (
                "MemorySaver 只在进程内，重启即丢；持久化请给 checkpoint_path"
                "（AsyncSqliteSaver）与待决门表。"
            )
        return RecoveryReport(
            runs_scanned=len(runs),
            gates_pending=gates_pending,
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

    def _gate_value(self, call: NodeInvocation) -> object:
        """payload 里显式给的 gate_id（原样保留，后端多为整型），没有就用线程号。"""
        for source in (call.extra, call.config):
            raw = source.get("gate_id")
            if raw is not None and str(raw).strip():
                return raw
        return self._thread_id(call)

    def _gate_id(self, call: NodeInvocation) -> str:
        """落盘主键：``_gate_value`` 的字符串形式，统一整型/字符串两种来源。"""
        return str(self._gate_value(call)).strip()

    def _gate_payload(self, call: NodeInvocation) -> dict[str, Any] | None:
        if not _is_gate(call):
            return None
        # gate_id 一并写进 payload：backend 从挂起事件里就能拿到续跑要用的键。
        return {
            "gate_id": self._gate_value(call),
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
            payload = self._interrupt_payload(call, interrupts)
            gate_id = str(payload["gate_id"])
            self._remember_pending(call, app, config, payload, gate_id)
            return NodeResult(
                status=NodeStatus.WAITING_HUMAN,
                summary=f"等待人工裁决：{call.name or call.node_key}",
            )
        result = self._result_of(out)
        if result is None:
            raise HarnessError(f"节点没有产出结果：run_id={call.run_id} node_key={call.node_key}")
        if _is_gate(call):
            # 门节点跑完（重入/重试）时清掉旧索引：已完成的门不该再被 recover 统计。
            self._forget_pending(self._gate_id(call))
        return result

    def _interrupt_payload(
        self, call: NodeInvocation, interrupts: Any
    ) -> dict[str, Any]:
        """取 ``interrupt()`` 的 payload；取不到就按调用重建，gate_id 始终补齐。"""
        first = interrupts[0] if interrupts else None
        value = getattr(first, "value", None)
        payload = (
            dict(value)
            if isinstance(value, Mapping)
            else dict(self._gate_payload(call) or {})
        )
        payload.setdefault("gate_id", self._gate_id(call))
        return payload

    def _remember_pending(
        self,
        call: NodeInvocation,
        app: Any,
        config: dict[str, Any],
        payload: Mapping[str, Any],
        gate_id: str,
    ) -> None:
        """挂起：先落盘再写缓存；落盘失败直接抛出，不静默丢索引。"""
        if self.pending_store is not None:
            self.pending_store.save(
                PendingRow.from_payload(
                    gate_id=gate_id,
                    run_id=call.run_id,
                    node_key=call.node_key,
                    attempt_no=call.attempt_no,
                    thread_id=self._thread_id(call),
                    payload=payload,
                )
            )
        self._pending_store[gate_id] = _Pending(
            call=call,
            # SQLite 模式的图绑在本次调用的连接上，连接已关；resume 时重编译。
            app=None if self.checkpoint_path is not None else app,
            config=config,
            payload=payload,
            gate_id=gate_id,
        )

    def _forget_pending(self, gate_id: str) -> None:
        self._pending_store.pop(gate_id, None)
        if self.pending_store is not None:
            self.pending_store.forget_gate(gate_id)

    @staticmethod
    def _result_of(out: Mapping[str, Any]) -> NodeResult | None:
        value = out.get("result")
        return value if isinstance(value, NodeResult) else None

    def _pending_for(self, run_id: str, gate_id: str) -> _Pending | None:
        """先按 gate_id 精确命中缓存；缓存里没有就退回同 run 的最近一条。"""
        exact = self._pending_store.get(gate_id)
        if exact is not None and exact.call.run_id == run_id:
            return exact
        for item in reversed(tuple(self._pending_store.values())):
            if item.call.run_id == run_id:
                return item
        return None

    def _load_pending(self, run_id: str, gate_id: str) -> _Pending | None:
        """落盘表回查：按 gate_id；``GateDecision.gate_id`` 对不上且该 run 只有一个门时兜底。"""
        store = self.pending_store
        if store is None:
            return None
        row = store.load(gate_id)
        if row is not None and row.run_id != run_id:
            raise HarnessError(
                f"门 {gate_id} 属于 run {row.run_id}，与传入的 {run_id} 不符"
            )
        if row is None:
            rows = store.pending(run_id)
            if len(rows) > 1:
                raise HarnessError(
                    f"run {run_id} 有 {len(rows)} 个待决门，gate_id={gate_id} 未命中；"
                    "请按挂起 payload 里的 gate_id 续跑"
                )
            row = rows[0] if rows else None
        return None if row is None else self._pending_from_row(row)

    @staticmethod
    def _pending_from_row(row: PendingRow) -> _Pending:
        """从落盘行还原续跑所需的最小上下文（线程号与节点身份都在行里）。"""
        try:
            decoded = json.loads(row.payload_json)
        except (TypeError, ValueError):  # pragma: no cover - 本类写出的 payload 一定可解
            decoded = {}
        payload = decoded if isinstance(decoded, dict) else {}
        call = NodeInvocation(
            run_id=row.run_id,
            node_id=0,
            node_key=row.node_key,
            type=str(payload.get("type") or ""),
            type_key=str(payload.get("type_key") or ""),
            name=str(payload.get("name") or ""),
            attempt_no=row.attempt_no,
        )
        config = {"configurable": {"thread_id": row.thread_id}}
        return _Pending(
            call=call, app=None, config=config, payload=payload, gate_id=row.gate_id
        )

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
