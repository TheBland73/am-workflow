"""P0-1 S3：唯一装配点、缺省内核、"门归后端"三件事的用例。

钉住四条，防止下一次「顺手」把它们改回去：
1. 不设 ``AM_KERNEL`` 时内核是 ``langgraph``（S3 翻的默认）；
2. 装配只有一处且幂等（重复调用不重复注册）；
3. 装出来的内核真的带着后端的 ``node_impl``，且后端分叉数据经 ``payload`` 回来；
4. 门的判定不经过内核（``GATE_IN_KERNEL=False``，一次都不碰桥）。
"""

from __future__ import annotations

import asyncio

import pytest

from am_contracts import NodeInvocation, NodeResult
from am_harness import LangGraphHarness, registry
from app.engine import harness_adapter, kernel_entry, runners


def test_default_kernel_is_langgraph(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(registry.KERNEL_ENV, raising=False)
    assert registry.kernel_name() == "langgraph"


def test_install_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "langgraph")
    assert kernel_entry.install() == "langgraph"
    registered = registry._FACTORIES["langgraph"]
    assert kernel_entry.install() == "langgraph"
    assert registry._FACTORIES["langgraph"] is registered, "第二次 install 不该重复注册"


def test_installed_kernel_carries_backend_node_impl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "langgraph")
    kernel_entry.install()
    kernel = registry.get_kernel()
    assert isinstance(kernel, LangGraphHarness)
    assert kernel.node_impl is not None, "没注入 node_impl 的内核是空壳，切默认就等于全挂"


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


def test_legacy_is_reachable_only_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "legacy")
    assert kernel_entry.install() == "legacy"
    assert registry.get_kernel().name == "legacy"
