"""在 LangGraph 上按图声明跑一遍 DAG（super-step 并发 + 失败即止）。

这一层只做「调度」：拿 `GraphSpec`（`uid/type_key` 的节点 + `kind` 的边）与一个执行函数，
按前向边算依赖，把同一批可跑的节点放进一个 super-step 并发执行；任一节点失败就停止派发
（已在跑的那批自然结束）。

不做的事（都属于旧内核 `backend/app/engine/orchestrator` 的职责）：重试退避、预算、
门挂起与续跑、落库、事件。返回值只回答「谁跑完了、各自什么结果、卡在谁身上」。
"""

from __future__ import annotations

import asyncio
import importlib
import operator
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from am_contracts.harness import GraphSpec, HarnessError, NodeResult, NodeStatus

#: 只有这三种边参与"先后"计算。`rework`/`reject`/`approve` 是回流语义，
#: 依赖它们会成环；返工由门与失败回流决定，不归图执行器解释。
FORWARD_KINDS = frozenset({"flow", "parallel", "join"})

#: 这两种完成状态不算"跑成功"，会让派发停下来。
HALT_STATUSES = frozenset({NodeStatus.FAILED, NodeStatus.CANCELLED})

NodeImpl = Callable[[Mapping[str, Any]], Awaitable[NodeResult]]


def _merge_dict(left: Mapping[str, Any], right: Mapping[str, Any]) -> dict[str, Any]:
    return {**left, **right}


def _keep_first_set(left: str | None, right: str | None) -> str | None:
    return left or right


class _GraphState(TypedDict):
    """跨 super-step 累积的图状态。前三个用 reducer 合并，`halted` 取首个非空。"""

    done: Annotated[list[str], operator.add]
    order: Annotated[list[str], operator.add]
    results: Annotated[dict[str, NodeResult], _merge_dict]
    halted: Annotated[str | None, _keep_first_set]


def _load(module: str) -> Any:
    return importlib.import_module(module)


def uid_of(node: Mapping[str, Any]) -> str:
    uid = str(node.get("uid") or "")
    if not uid:
        raise HarnessError("节点缺少 uid，无法建图")
    return uid


def dependencies(spec: GraphSpec) -> dict[str, tuple[str, ...]]:
    """前向依赖表 `uid -> 必须先完成的 uid`；悬空边、自环、重复 uid 直接报错。"""
    uids = [uid_of(node) for node in spec.nodes]
    if len(set(uids)) != len(uids):
        raise HarnessError("存在重复 uid")
    known = set(uids)
    deps: dict[str, list[str]] = {uid: [] for uid in uids}
    for edge in spec.edges:
        kind = str(edge.get("kind") or "flow")
        if kind not in FORWARD_KINDS:
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        if src not in known or dst not in known:
            raise HarnessError(f"边指向不存在的节点：{src} -> {dst}")
        if src == dst:
            raise HarnessError(f"节点自环：{src}")
        if src not in deps[dst]:
            deps[dst].append(src)
    return {uid: tuple(items) for uid, items in deps.items()}


def waves(spec: GraphSpec) -> tuple[tuple[str, ...], ...]:
    """把节点分层（每层内部并行）。成环时抛 `HarnessError`。"""
    deps = dependencies(spec)
    layers: list[tuple[str, ...]] = []
    done: set[str] = set()
    pending = list(deps)
    while pending:
        layer = tuple(uid for uid in pending if all(dep in done for dep in deps[uid]))
        if not layer:
            raise HarnessError(f"图里有环，无法排序：{sorted(pending)}")
        layers.append(layer)
        done.update(layer)
        pending = [uid for uid in pending if uid not in done]
    return tuple(layers)


@dataclass(frozen=True, slots=True)
class GraphRunResult:
    """一次图执行的结果。`halted` 非空表示有节点失败、后续节点没再派发。"""

    results: Mapping[str, NodeResult]
    order: tuple[str, ...]
    halted: str | None = None
    started: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.halted is None and all(
            item.status not in HALT_STATUSES for item in self.results.values()
        )


def _node_of(spec: GraphSpec, uid: str) -> Mapping[str, Any]:
    for node in spec.nodes:
        if uid_of(node) == uid:
            return node
    raise HarnessError(f"节点不存在：{uid}")


def _router(
    deps: Mapping[str, tuple[str, ...]],
    spec: GraphSpec,
    state: Mapping[str, Any],
) -> list[Any]:
    """选出本 super-step 可跑的节点，返回 `Send` 列表或 `END`。"""
    end = _load("langgraph.graph").END
    send_cls = _load("langgraph.types").Send
    if state.get("halted"):
        return [end]
    done = set(state.get("done") or ())
    claimed = set((state.get("results") or {}).keys())
    ready = [
        uid
        for uid in (uid_of(node) for node in spec.nodes)
        if uid not in done and uid not in claimed and all(dep in done for dep in deps[uid])
    ]
    if not ready:
        return [end]
    return [send_cls("work", {"uid": uid}) for uid in ready]


async def run_graph(
    spec: GraphSpec,
    node_impl: NodeImpl,
    *,
    max_parallel: int = 4,
) -> GraphRunResult:
    """按 `spec` 跑一遍。`max_parallel` 限制同一 super-step 的并发度。"""
    deps = dependencies(spec)
    if not spec.nodes:
        return GraphRunResult(results={}, order=())

    graph_mod = _load("langgraph.graph")
    state_graph = graph_mod.StateGraph
    start_node = graph_mod.START
    end_node = graph_mod.END

    semaphore = asyncio.Semaphore(max(1, max_parallel))
    started: list[str] = []

    async def work(payload: Mapping[str, Any]) -> dict[str, Any]:
        uid = str(payload["uid"])
        started.append(uid)
        async with semaphore:
            result = await node_impl(_node_of(spec, uid))
        return {
            "done": [uid],
            "order": [uid],
            "results": {uid: result},
            "halted": uid if result.status in HALT_STATUSES else None,
        }

    builder = state_graph(_GraphState)
    builder.add_node("dispatch", lambda _state: {})
    builder.add_node("work", work)
    builder.add_edge(start_node, "dispatch")
    builder.add_conditional_edges(
        "dispatch",
        lambda state: _router(deps, spec, state),
        ["work", end_node],
    )
    builder.add_edge("work", "dispatch")
    app = builder.compile()

    raw = await app.ainvoke(
        {"done": [], "order": [], "results": {}, "halted": None},
        config={"recursion_limit": max(10, len(spec.nodes) * 4)},
    )
    return GraphRunResult(
        results=dict(raw.get("results") or {}),
        order=tuple(raw.get("order") or ()),
        halted=raw.get("halted"),
        started=tuple(started),
    )
