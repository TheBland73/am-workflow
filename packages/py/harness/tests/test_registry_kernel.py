"""唯一内核注册表的用例（P1-4 起没有开关）。

P0-1 S1 把 run 级灰度换成一个开关，P1-4 把开关本身也删了：内核写死 ``langgraph``，
环境变量不再参与选择，写错名字照样报错、不回落。这里钉三件事——唯一内核、开关面确实
没了（防止下一个人顺手加回来）、注册表本身仍然可用。
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from am_contracts import (
    GateDecision,
    HarnessError,
    NodeInvocation,
    NodeResult,
    NodeStatus,
    RecoveryReport,
)
from am_harness import registry


class _Stub:
    """替代实现：只记名字，execute/resume 不做事。"""

    def __init__(self, name: str) -> None:
        self.name = name

    async def execute(self, call: NodeInvocation) -> NodeResult:
        return NodeResult(status=NodeStatus.DONE)

    async def resume(self, run_id: str, decision: GateDecision) -> None:
        return None

    async def recover(self, run_id: str | None = None) -> RecoveryReport:
        return RecoveryReport()


def _factory(name: str) -> Callable[[], _Stub]:
    def build() -> _Stub:
        return _Stub(name)

    return build


@pytest.fixture
def stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    """注册 langgraph/beta 两个替身。没有第三个名字——没有第二内核。"""
    for name in ("langgraph", "beta"):
        monkeypatch.setitem(registry._FACTORIES, name, _factory(name))


## 唯一内核 ------------------------------------------------------------------


def test_kernel_is_langgraph(stubs: None) -> None:
    assert registry.kernel_name() == registry.KERNEL == "langgraph"
    assert registry.get_kernel().name == "langgraph"


def test_kernel_is_a_registered_kernel(stubs: None) -> None:
    assert registry.KERNEL in registry.available()


def test_each_call_builds_a_fresh_instance(stubs: None) -> None:
    """注册表不缓存实例：按 run 缓存是桥接层的事（LangGraph 的待决门跟着实例走）。"""
    assert registry.get_kernel() is not registry.get_kernel()


## 开关面已删：环境变量不再参与选择，也不许新符号回来 ---------------------------


def test_kernel_env_does_not_select_anything(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """有人把旧变量设回 ``legacy`` 也选不中：这个名字已经不存在。"""
    monkeypatch.setenv("AM_KERNEL", "legacy")
    assert registry.get_kernel().name == "langgraph"


def test_no_kernel_switch_left() -> None:
    """开关本身、缺省值、按 run 的灰度符号，一个都不许回来。"""
    for gone in (
        "KERNEL_ENV",
        "DEFAULT_KERNEL",
        "harness_for_run",
        "_ROLLOUT_ENV",
        "_parse_rollout",
        "_bucket",
    ):
        assert not hasattr(registry, gone), gone


def test_module_does_not_read_environment() -> None:
    """源码里不许再读环境变量：留着它就是把「内核是契约」重新变成开关。"""
    source = registry.__file__
    assert source is not None
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "environ" not in text
    assert "getenv" not in text


## 写错就报错：不回落、不 warning ----------------------------------------------


@pytest.mark.parametrize("raw", ["ghost", "langgraph:0.2", "0", "1", "LANGGRAPH", "-1"])
def test_unknown_explicit_name_raises(stubs: None, raw: str) -> None:
    with pytest.raises(HarnessError, match="未注册"):
        registry.get_harness(raw)


def test_error_message_lists_available(stubs: None) -> None:
    with pytest.raises(HarnessError, match="未注册") as caught:
        registry.get_harness("ghost")
    assert "beta" in str(caught.value)  # 可用清单要能直接抄


## 注册表本身 ----------------------------------------------------------------


def test_get_harness_returns_registered_name(stubs: None) -> None:
    assert registry.get_harness("beta").name == "beta"


def test_register_overrides_factory(stubs: None) -> None:
    registry.register("beta", _factory("beta-v2"))
    assert registry.get_harness("beta").name == "beta-v2"


def test_available_is_sorted(stubs: None) -> None:
    assert registry.available() == sorted(registry.available())


def test_langgraph_without_dependency_raises_instead_of_falling_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing() -> _Stub:
        raise HarnessError("LangGraphHarness 需要 langgraph（可选依赖）")

    monkeypatch.setitem(registry._FACTORIES, "langgraph", missing)

    with pytest.raises(HarnessError, match="可选依赖"):
        registry.get_kernel()


def test_no_alternate_kernel_factory_registered() -> None:
    """真包初始化后注册表里只有 langgraph：``legacy`` 不再是一个可选名字。"""
    am_harness = pytest.importorskip("am_harness")
    assert "legacy" not in am_harness.available()
    assert am_harness.kernel_name() == "langgraph"
