"""run 级灰度（``AM_HARNESS_ROLLOUT``）的用例。

覆盖四条规则：未设 / 比例 ``<= 0`` / 比例 ``>= 1`` / 中间按稳定哈希分桶；
另外钉住幂等、写坏时回落、选中的实现不可用时静默回落 legacy。
"""

from __future__ import annotations

import hashlib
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


def _bucket(run_id: str) -> float:
    """与实现同一公式：用来挑样本，而不是复述实现。"""
    digest = hashlib.sha256(run_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 2**32


def _run_where(predicate: Callable[[float], bool]) -> str:
    for i in range(10_000):
        run_id = f"bucket-{i}"
        if predicate(_bucket(run_id)):
            return run_id
    raise AssertionError("找不到满足分桶条件的 run_id")


@pytest.fixture
def stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    """注册 alpha/beta/legacy 三个替身，进程级默认设成 beta。"""
    for name in ("alpha", "beta", "legacy"):
        monkeypatch.setitem(registry._FACTORIES, name, _factory(name))
    monkeypatch.setenv(registry._DEFAULT_ENV, "beta")
    monkeypatch.delenv(registry._ROLLOUT_ENV, raising=False)


## 四条规则 ------------------------------------------------------------------


def test_rollout_unset_uses_process_default(stubs: None) -> None:
    assert registry.harness_for_run("run-1").name == "beta"


def test_zero_ratio_uses_process_default_even_if_bucket_would_match(
    stubs: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "alpha:0")
    run_id = _run_where(lambda value: value < 0.01)
    assert registry.harness_for_run(run_id).name == "beta"


def test_negative_ratio_uses_process_default(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "alpha:-0.1")
    assert registry.harness_for_run("run-1").name == "beta"


def test_full_ratio_selects_named_impl(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "alpha:1")
    assert registry.harness_for_run("whatever").name == "alpha"


def test_ratio_above_one_selects_named_impl(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "alpha:1.5")
    assert registry.harness_for_run("whatever").name == "alpha"


def test_mid_ratio_buckets_by_stable_hash(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "alpha:0.3")
    for i in range(200):
        run_id = f"run-{i}"
        expected = "alpha" if _bucket(run_id) < 0.3 else "beta"
        assert registry.harness_for_run(run_id).name == expected


## 幂等与配置入口 ------------------------------------------------------------


def test_same_run_id_always_same_answer(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "alpha:0.5")
    picked = [
        _run_where(lambda value: value < 0.5),
        _run_where(lambda value: value >= 0.5),
    ]
    for run_id in picked:
        answers = {registry.harness_for_run(run_id).name for _ in range(20)}
        assert len(answers) == 1


def test_explicit_config_overrides_environ(stubs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "beta:1")
    assert registry.harness_for_run("r", config={"AM_HARNESS_ROLLOUT": "alpha:1"}).name == "alpha"


def test_empty_config_rollout_uses_config_default(stubs: None) -> None:
    config = {"AM_HARNESS_ROLLOUT": "", "AM_HARNESS": "legacy"}
    assert registry.harness_for_run("r", config=config).name == "legacy"


## 写坏与缺实现：只 warning，不抛 ------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    ["alpha", "alpha:", ":0.5", "alpha:abc", "alpha:nan", "alpha:inf", "alpha:  "],
)
def test_malformed_rollout_warns_and_falls_back(
    stubs: None, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, raw)
    with pytest.warns(RuntimeWarning, match="解析失败"):
        assert registry.harness_for_run("run-1").name == "beta"


def test_unavailable_impl_warns_and_falls_back_to_process_default(
    stubs: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(registry._ROLLOUT_ENV, "ghost:1")
    with pytest.warns(RuntimeWarning, match="不可用"):
        assert registry.harness_for_run("run-1").name == "beta"


def test_unavailable_impl_and_default_falls_back_to_legacy(stubs: None) -> None:
    config = {"AM_HARNESS_ROLLOUT": "ghost:1", "AM_HARNESS": "ghost"}
    with pytest.warns(RuntimeWarning, match="不可用"):
        assert registry.harness_for_run("run-1", config=config).name == "legacy"


def test_langgraph_without_dependency_falls_back_to_legacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实现走一遍：把 langgraph 工厂换成「缺依赖」的替身，灰度必须不炸。"""
    monkeypatch.setitem(registry._FACTORIES, "legacy", _factory("legacy"))

    def missing() -> _Stub:
        raise HarnessError("LangGraphHarness 需要 langgraph（可选依赖）")

    monkeypatch.setitem(registry._FACTORIES, "langgraph", missing)
    monkeypatch.setenv(registry._ROLLOUT_ENV, "langgraph:1")
    monkeypatch.delenv(registry._DEFAULT_ENV, raising=False)

    with pytest.warns(RuntimeWarning, match="不可用"):
        assert registry.harness_for_run("run-1").name == "legacy"
