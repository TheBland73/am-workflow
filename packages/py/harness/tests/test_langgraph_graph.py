"""`langgraph_graph` 的用例：分层、并发、失败即止。

图执行器只调度，所以用例全部用桩函数，不碰 LangGraph 的门与检查点（那是
`langgraph.py` 的 `LangGraphHarness` 负责的另一半）。
"""

from __future__ import annotations

import asyncio
import importlib.util

import pytest

from am_contracts.harness import GraphSpec, HarnessError, NodeResult, NodeStatus
from am_harness.langgraph_graph import GraphRunResult, dependencies, run_graph, waves

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("langgraph") is None,
    reason="本机未装 langgraph",
)


def spec_of(
    nodes: tuple[str, ...],
    edges: tuple[tuple[str, str, str], ...] = (),
    *,
    extra: dict[str, dict[str, object]] | None = None,
) -> GraphSpec:
    node_items = tuple({"uid": uid, **(extra or {}).get(uid, {})} for uid in nodes)
    edge_items = tuple({"from": src, "to": dst, "kind": kind} for src, dst, kind in edges)
    return GraphSpec(template_key="t", nodes=node_items, edges=edge_items, definition_hash="hash")


def run(coro: object) -> object:
    return asyncio.run(coro)  # type: ignore[arg-type]


## 分层与依赖 ----------------------------------------------------------------


def test_dependencies_ignore_flowback_edges() -> None:
    spec = spec_of(
        ("a", "b"),
        (("a", "b", "flow"), ("b", "a", "rework"), ("b", "a", "reject"), ("b", "a", "approve")),
    )
    assert dependencies(spec) == {"a": (), "b": ("a",)}


def test_waves_for_diamond() -> None:
    spec = spec_of(
        ("a", "b", "c", "d"),
        (("a", "b", "flow"), ("a", "c", "parallel"), ("b", "d", "flow"), ("c", "d", "join")),
    )
    assert waves(spec) == (("a",), ("b", "c"), ("d",))


def test_waves_reject_cycle() -> None:
    spec = spec_of(("a", "b"), (("a", "b", "flow"), ("b", "a", "flow")))
    with pytest.raises(HarnessError, match="环"):
        waves(spec)


def test_dangling_edge_raises() -> None:
    spec = spec_of(("a",), (("a", "ghost", "flow"),))
    with pytest.raises(HarnessError, match="不存在的节点"):
        dependencies(spec)


def test_duplicate_uid_raises() -> None:
    spec = GraphSpec(template_key="t", nodes=({"uid": "a"}, {"uid": "a"}))
    with pytest.raises(HarnessError, match="重复 uid"):
        dependencies(spec)


def test_self_loop_raises() -> None:
    spec = spec_of(("a",), (("a", "a", "flow"),))
    with pytest.raises(HarnessError, match="自环"):
        dependencies(spec)


def test_missing_uid_raises() -> None:
    spec = GraphSpec(template_key="t", nodes=({"name": "x"},))
    with pytest.raises(HarnessError, match="缺少 uid"):
        dependencies(spec)


## 执行 --------------------------------------------------------------------


def test_runs_in_dependency_order() -> None:
    spec = spec_of(("a", "b", "c"), (("a", "b", "flow"), ("b", "c", "flow")))
    seen: list[str] = []

    async def impl(node: dict[str, object]) -> NodeResult:
        seen.append(str(node["uid"]))
        return NodeResult(status=NodeStatus.DONE, summary="ok")

    result = run(run_graph(spec, impl))  # type: ignore[arg-type]
    assert isinstance(result, GraphRunResult)
    assert result.ok is True
    assert seen == ["a", "b", "c"]
    assert result.order == ("a", "b", "c")
    assert result.halted is None


def test_parallel_super_step_runs_concurrently_and_join_waits() -> None:
    spec = spec_of(
        ("a", "b", "c", "d"),
        (("a", "b", "flow"), ("a", "c", "parallel"), ("b", "d", "flow"), ("c", "d", "join")),
    )
    running = 0
    peak = 0
    finished: list[str] = []

    async def impl(node: dict[str, object]) -> NodeResult:
        nonlocal running, peak
        uid = str(node["uid"])
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1
        finished.append(uid)
        return NodeResult(status=NodeStatus.DONE, summary="ok")

    result = run(run_graph(spec, impl, max_parallel=4))  # type: ignore[arg-type]
    assert isinstance(result, GraphRunResult)
    assert peak == 2, "b 与 c 应落在同一个 super-step"
    assert finished[-1] == "d", "join 必须等两个上游都完成"
    assert set(result.started) == {"a", "b", "c", "d"}


def test_max_parallel_one_serializes() -> None:
    spec = spec_of(("a", "b", "c"), (("a", "b", "flow"), ("a", "c", "parallel")))
    running = 0
    peak = 0

    async def impl(node: dict[str, object]) -> NodeResult:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return NodeResult(status=NodeStatus.DONE, summary="ok")

    run(run_graph(spec, impl, max_parallel=1))  # type: ignore[arg-type]
    assert peak == 1


def test_failure_halts_downstream() -> None:
    spec = spec_of(("a", "b", "c"), (("a", "b", "flow"), ("b", "c", "flow")))
    seen: list[str] = []

    async def impl(node: dict[str, object]) -> NodeResult:
        uid = str(node["uid"])
        seen.append(uid)
        if uid == "b":
            return NodeResult(status=NodeStatus.FAILED, summary="boom")
        return NodeResult(status=NodeStatus.DONE, summary="ok")

    result = run(run_graph(spec, impl))  # type: ignore[arg-type]
    assert isinstance(result, GraphRunResult)
    assert result.halted == "b"
    assert result.ok is False
    assert seen == ["a", "b"], "c 不该被派发"
    assert result.results["b"].status is NodeStatus.FAILED


def test_cancelled_also_halts() -> None:
    spec = spec_of(("a", "b"), (("a", "b", "flow"),))

    async def impl(node: dict[str, object]) -> NodeResult:
        if node["uid"] == "a":
            return NodeResult(status=NodeStatus.CANCELLED, summary="stopped")
        return NodeResult(status=NodeStatus.DONE, summary="ok")

    result = run(run_graph(spec, impl))  # type: ignore[arg-type]
    assert isinstance(result, GraphRunResult)
    assert result.halted == "a"
    assert "b" not in result.results


def test_empty_spec_returns_empty_result() -> None:
    result = run(run_graph(GraphSpec(template_key="empty"), _never))  # type: ignore[arg-type]
    assert isinstance(result, GraphRunResult)
    assert result.results == {}
    assert result.order == ()
    assert result.ok is True


async def _never(node: dict[str, object]) -> NodeResult:  # pragma: no cover - 空图不该被调用
    raise AssertionError("空图不应调用执行函数")


def test_node_mapping_is_forwarded_intact() -> None:
    spec = spec_of(("a",), extra={"a": {"type_key": "exec.dev", "role_key": "dev"}})
    seen: list[dict[str, object]] = []

    async def impl(node: dict[str, object]) -> NodeResult:
        seen.append(dict(node))
        return NodeResult(status=NodeStatus.DONE, summary="ok")

    run(run_graph(spec, impl))  # type: ignore[arg-type]
    assert seen == [{"uid": "a", "type_key": "exec.dev", "role_key": "dev"}]
