"""LangGraphHarness 的行为用例：逐节点执行、门挂起/恢复、恢复报告、缺依赖与误用。

放在 `packages/py/harness/tests/` 而不是 `backend/tests/`：这些用例只碰契约与 harness，
不碰 FastAPI/DB；CI 里由单独的 harness job 安装 langgraph 后运行（backend job 不装）。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from am_contracts import GateDecision, HarnessError, NodeInvocation, NodeResult, NodeStatus
from am_harness import LangGraphHarness

pytest.importorskip("langgraph", reason="可选依赖 langgraph 未安装")


def _call(
    *,
    run_id: str = "r1",
    node_key: str = "dev_T1",
    type_key: str = "agent.dev",
    attempt_no: int = 1,
) -> NodeInvocation:
    return NodeInvocation(
        run_id=run_id,
        node_id=7,
        node_key=node_key,
        type=type_key,
        type_key=type_key,
        name="开发 T1",
        phase="develop",
        attempt_id=0,
        attempt_no=attempt_no,
        config={},
    )


def _done(summary: str = "ok") -> NodeResult:
    return NodeResult(
        status=NodeStatus.DONE,
        summary=summary,
        artifact_kind="dev",
        artifact_version=1,
    )


def test_execute_runs_node_impl_and_keeps_thread_idempotent() -> None:
    seen: list[str] = []

    async def impl(call: NodeInvocation) -> NodeResult:
        seen.append(call.node_key)
        return _done()

    harness = LangGraphHarness(node_impl=impl)
    first = asyncio.run(harness.execute(_call()))
    second = asyncio.run(harness.execute(_call()))

    assert first.status is NodeStatus.DONE
    assert second.status is NodeStatus.DONE
    assert seen == ["dev_T1", "dev_T1"]


def test_gate_suspends_then_resume_completes() -> None:
    calls: list[str] = []

    async def impl(call: NodeInvocation) -> NodeResult:
        calls.append(call.node_key)
        return _done("已按裁决放行")

    harness = LangGraphHarness(node_impl=impl)
    suspended = asyncio.run(harness.execute(_call(node_key="gate_accept", type_key="human.gate")))

    assert suspended.status is NodeStatus.WAITING_HUMAN
    assert calls == []  # interrupt 之前不许有副作用：节点实现没被调用

    decision = GateDecision(gate_id=11, action="approve")
    asyncio.run(harness.resume("r1", decision))

    assert calls == ["gate_accept"]
    report = asyncio.run(harness.recover("r1"))
    assert report.gates_pending == 0


def test_resume_without_pending_raises() -> None:
    harness = LangGraphHarness(node_impl=_resolved)
    with pytest.raises(HarnessError, match="没有等待裁决"):
        asyncio.run(harness.resume("nope", GateDecision(gate_id=1, action="approve")))


def test_recover_counts_pending_gates_per_run() -> None:
    async def impl(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 门不会走到这
        return _done()

    harness = LangGraphHarness(node_impl=impl)
    asyncio.run(harness.execute(_call(run_id="r1", node_key="gate_a", type_key="human.gate")))
    asyncio.run(harness.execute(_call(run_id="r2", node_key="gate_b", type_key="human.gate")))

    all_runs = asyncio.run(harness.recover())
    only_r2 = asyncio.run(harness.recover("r2"))

    assert (all_runs.runs_scanned, all_runs.gates_pending) == (2, 2)
    assert (only_r2.runs_scanned, only_r2.gates_pending) == (1, 1)
    assert any("MemorySaver" in note for note in all_runs.notes)


def test_execute_without_node_impl_raises() -> None:
    harness = LangGraphHarness()
    with pytest.raises(HarnessError, match="node_impl"):
        asyncio.run(harness.execute(_call()))


def test_resume_with_edited_body_clears_pending() -> None:
    """「改完再通过」要能把正文与 kind 一起带进去，恢复后不再挂起。"""

    async def impl(call: NodeInvocation) -> NodeResult:
        return _done("按改后正文放行")

    harness = LangGraphHarness(node_impl=impl)
    asyncio.run(harness.execute(_call(node_key="gate_edit", type_key="human.gate")))

    decision = GateDecision(
        gate_id=3,
        action="edit_and_approve",
        edited_body="# 改完的正文",
        artifact_kind="requirement",
    )
    asyncio.run(harness.resume("r1", decision))

    report = asyncio.run(harness.recover("r1"))
    assert report.gates_pending == 0
    assert harness._decision_payload(decision)["artifact_kind"] == "requirement"


def test_concurrent_execute_on_one_instance_keeps_its_own_call() -> None:
    """同一个内核实例上的并发 execute 不能互相串台。

    调度器把同一波次的节点用 ``asyncio.gather`` 并发跑（``flow/scheduling.py``），
    而内核实例按 run 缓存（``harness_bridge._HARNESSES``）。早先用实例字段记
    「当前尝试」，后发起的调用会覆盖先发起的：先发起的那次节点实际执行了别人的
    invocation，自己的行还被标成 done（实测同一波的两个 dev 节点都执行了后一个任务）。
    """
    seen: list[str] = []

    async def impl(call: NodeInvocation) -> NodeResult:
        await asyncio.sleep(0.01)  # 让两个调用真正交错，而不是排队跑完
        seen.append(call.node_key)
        return _done(call.node_key)

    harness = LangGraphHarness(node_impl=impl)

    async def both() -> list[NodeResult]:
        return await asyncio.gather(
            harness.execute(_call(node_key="dev_T1")),
            harness.execute(_call(node_key="dev_T2")),
        )

    first, second = asyncio.run(both())

    assert sorted(seen) == ["dev_T1", "dev_T2"]
    assert first.summary == "dev_T1"
    assert second.summary == "dev_T2"


async def _resolved(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 仅用于类型
    return replace(_done(), summary=call.node_key)
