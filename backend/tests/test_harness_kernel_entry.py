"""P0-1 S3 + P1-4：唯一装配点、唯一内核、"门归后端"三件事的用例。

钉住四条，防止下一次「顺手」把它们改回去：
1. 内核只有一个 ``langgraph``，旧的 ``AM_KERNEL`` 环境变量设成什么都不影响选择；
2. 装配只有一处且幂等（重复调用不重复注册）；
3. 装出来的内核真的带着后端的 ``node_impl``，且后端分叉数据经 ``payload`` 回来；
4. 门的判定不经过内核（``GATE_IN_KERNEL=False``，一次都不碰桥）。
"""

from __future__ import annotations

import asyncio

import pytest

from am_contracts import NodeInvocation, NodeResult
from am_harness import LangGraphHarness, registry
from app.engine import harness_adapter, kernel_entry, nodes as runners


def test_kernel_is_langgraph() -> None:
    assert registry.kernel_name() == "langgraph"
    assert kernel_entry.install() == "langgraph"


def test_install_is_idempotent() -> None:
    assert kernel_entry.install() == "langgraph"
    registered = registry._FACTORIES["langgraph"]
    assert kernel_entry.install() == "langgraph"
    assert registry._FACTORIES["langgraph"] is registered, "第二次 install 不该重复注册"


def test_installed_kernel_carries_backend_node_impl() -> None:
    kernel_entry.install()
    kernel = registry.get_kernel()
    assert isinstance(kernel, LangGraphHarness)
    assert kernel.node_impl is not None, "没注入 node_impl 的内核是空壳，切默认就等于全挂"


def test_old_env_var_no_longer_selects_a_kernel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AM_KERNEL", "legacy")
    assert kernel_entry.install() == "langgraph"
    assert registry.get_kernel().name == "langgraph"


def test_node_impl_round_trips_through_runners(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    async def fake_execute(ctx: object) -> dict:
        seen["node_key"] = ctx.node_key  # type: ignore[attr-defined]
        seen["type_key"] = ctx.type_key  # type: ignore[attr-defined]
        return {"summary": "评审阻塞", "verdict": "block", "targets": ["design"]}

    monkeypatch.setattr(runners, "execute_node", fake_execute)
    invocation = NodeInvocation(
        run_id="r1", node_id=1, node_key="review", type="AGENT", type_key="review")
    result = asyncio.run(kernel_entry._node_impl(invocation))
    assert isinstance(result, NodeResult)
    assert seen == {"node_key": "review", "type_key": "review"}
    payload = dict(result.payload)
    assert payload["verdict"] == "block"
    assert payload["targets"] == ["design"]


def test_node_impl_propagates_backend_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(ctx: object) -> dict:
        raise RuntimeError("后端炸了")

    monkeypatch.setattr(runners, "execute_node", boom)
    invocation = NodeInvocation(run_id="r1", node_id=1, node_key="k", type="AGENT")
    with pytest.raises(RuntimeError):
        asyncio.run(kernel_entry._node_impl(invocation))


def test_gate_belongs_to_backend() -> None:
    assert harness_adapter.GATE_IN_KERNEL is False


def test_decide_gate_never_touches_the_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []

    async def fake_resume(*args: object) -> None:
        calls.append(args)

    monkeypatch.setattr(harness_adapter.harness_bridge, "resume", fake_resume)
    decided = asyncio.run(
        harness_adapter.decide_gate("r1", gate_id=7, action="approve"))
    assert decided is False
    assert calls == [], "门归后端期间不该把裁决回放给内核"
