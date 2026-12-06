"""单内核开关（``AM_KERNEL``）的用例。

P0-1 S1 把 run 级灰度（``AM_HARNESS_ROLLOUT`` + 稳定哈希分桶）换成一个开关：未设走
``DEFAULT_KERNEL``、写错就报错、不再有任何「静默回落」。这里钉三件事——解析规则、
报错而不是回落、以及灰度面确实没了（防止下一个人顺手加回来）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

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
    """注册 legacy/langgraph/beta 三个替身，并清掉环境变量。"""
    for name in ("legacy", "langgraph", "beta"):
        monkeypatch.setitem(registry._FACTORIES, name, _factory(name))
    monkeypatch.delenv(registry.KERNEL_ENV, raising=False)


## 解析规则 ------------------------------------------------------------------


def test_unset_uses_default_kernel(stubs: None) -> None:
    assert registry.get_kernel().name == registry.DEFAULT_KERNEL


def test_default_kernel_is_a_registered_kernel(stubs: None) -> None:
    assert registry.DEFAULT_KERNEL in registry.available()


def test_env_selects_kernel(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "beta")
    assert registry.get_kernel().name == "beta"


def test_legacy_is_still_selectable(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "legacy")
    assert registry.get_kernel().name == "legacy"


def test_langgraph_is_selectable(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "langgraph")
    assert registry.get_kernel().name == "langgraph"


def test_blank_value_means_default(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "   ")
    assert registry.get_kernel().name == registry.DEFAULT_KERNEL


def test_value_is_stripped(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "  beta  ")
    assert registry.get_kernel().name == "beta"


## 写错就报错：不回落、不 warning ----------------------------------------------


@pytest.mark.parametrize(
    "raw",
    ["ghost", "langgraph:0.2", "0", "1", "LANGGRAPH", "legacy,langgraph", "-1"],
)
def test_unknown_value_raises_instead_of_falling_back(
    stubs: None, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, raw)
    with pytest.raises(HarnessError):
        registry.get_kernel()


def test_error_message_names_env_and_available(stubs: None) -> None:
    with pytest.raises(HarnessError, match=registry.KERNEL_ENV) as caught:
        registry.kernel_name({registry.KERNEL_ENV: "ghost"})
    message = str(caught.value)
    assert "beta" in message  # 可用清单要能直接抄
    assert "不回落" in message


## 配置入口 ------------------------------------------------------------------


def test_config_overrides_environ(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "legacy")
    assert registry.get_kernel({registry.KERNEL_ENV: "beta"}).name == "beta"


def test_config_mapping_is_not_mutated(stubs: None) -> None:
    config: Mapping[str, str] = {registry.KERNEL_ENV: "beta"}
    registry.get_kernel(config)
    assert dict(config) == {registry.KERNEL_ENV: "beta"}


def test_get_harness_unknown_name_raises(stubs: None) -> None:
    with pytest.raises(HarnessError, match="未注册"):
        registry.get_harness("ghost")


def test_get_harness_explicit_name_skips_env(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry.KERNEL_ENV, "ghost")
    assert registry.get_harness("beta").name == "beta"


## 注册表本身 ----------------------------------------------------------------


def test_register_overrides_factory(stubs: None) -> None:
    registry.register("beta", _factory("beta-v2"))
    assert registry.get_harness("beta").name == "beta-v2"


def test_available_is_sorted(stubs: None) -> None:
    assert registry.available() == sorted(registry.available())


def test_each_call_builds_a_fresh_instance(stubs: None) -> None:
    """注册表不缓存实例：按 run 缓存是桥接层的事（LangGraph 的待决门跟着实例走）。"""
    assert registry.get_kernel() is not registry.get_kernel()


def test_kernel_env_name_is_the_documented_one() -> None:
    assert registry.KERNEL_ENV == "AM_KERNEL"


def test_no_rollout_surface_left() -> None:
    """灰度的全部符号都不许回来：它意味着又一次「两种内核按 run 混跑」。"""
    for gone in ("harness_for_run", "_ROLLOUT_ENV", "_parse_rollout", "_bucket"):
        assert not hasattr(registry, gone), gone


def test_langgraph_without_dependency_raises_instead_of_falling_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing() -> _Stub:
        raise HarnessError("LangGraphHarness 需要 langgraph（可选依赖）")

    monkeypatch.setitem(registry._FACTORIES, "legacy", _factory("legacy"))
    monkeypatch.setitem(registry._FACTORIES, "langgraph", missing)
    monkeypatch.setenv(registry.KERNEL_ENV, "langgraph")

    with pytest.raises(HarnessError, match="可选依赖"):
        registry.get_kernel()
