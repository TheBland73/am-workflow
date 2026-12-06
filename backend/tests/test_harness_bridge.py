"""``harness_bridge`` 的转发与错误传播用例。

用桩模块替换 ``harness_bridge._load``：不装 langgraph、不碰真内核。
内核选择的解析规则另由 ``packages/py/harness/tests/test_registry_kernel.py`` 从注册表
层钉住，这里只验桥接层「转发到同一个实例」且「不把内核错误吞掉」。
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from app.engine import harness_adapter, harness_bridge

pytest.importorskip("am_harness")


@dataclass
class _StubCall:
    run_id: str = "r1"


class _StubHarness:
    name = "stub"

    def __init__(self) -> None:
        self.executed: list[object] = []
        self.resumed: list[tuple[str, object]] = []

    async def execute(self, call: object) -> str:
        self.executed.append(call)
        return "node-result"

    async def resume(self, run_id: str, decision: object) -> None:
        self.resumed.append((run_id, decision))


class _StubModule:
    def __init__(self) -> None:
        self.harness = _StubHarness()
        self.calls = 0

    def get_kernel(self) -> _StubHarness:
        self.calls += 1
        return self.harness


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    """桥接层按 run 缓存实例；用例之间必须隔离，否则桩会串台。"""
    harness_bridge._HARNESSES.clear()
    yield
    harness_bridge._HARNESSES.clear()


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> _StubModule:
    module = _StubModule()
    monkeypatch.setattr(harness_bridge, "_load", lambda: module)
    return module


## 转发 ----------------------------------------------------------------------


def test_execute_forwards_to_harness(stub: _StubModule) -> None:
    call = _StubCall()

    out = asyncio.run(harness_bridge.execute(call))

    assert out == "node-result"
    assert stub.harness.executed == [call]
    assert stub.calls == 1


def test_resume_forwards_to_the_same_instance(stub: _StubModule) -> None:
    asyncio.run(harness_bridge.execute(_StubCall()))
    decision = object()

    asyncio.run(harness_bridge.resume("r1", decision))

    assert stub.harness.resumed == [("r1", decision)]
    assert stub.calls == 1  # 命中缓存，没有重新取内核


def test_forget_releases_the_cached_instance(stub: _StubModule) -> None:
    asyncio.run(harness_bridge.execute(_StubCall()))
    harness_bridge.forget("r1")

    asyncio.run(harness_bridge.execute(_StubCall()))

    assert stub.calls == 2


## 名字与错误传播 ------------------------------------------------------------


def test_harness_name_comes_from_selected_harness(stub: _StubModule) -> None:
    assert harness_bridge.harness_name() == "stub"


def test_harness_name_takes_no_run_scope() -> None:
    """名字由 ``AM_KERNEL`` 决定，与 run 无关：签名里不能再出现 run_id。"""
    assert list(inspect.signature(harness_bridge.harness_name).parameters) == []


def test_kernel_error_propagates_out_of_the_bridge(stub: _StubModule,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> object:
        raise ValueError("AM_KERNEL=ghost 不是已注册的执行内核")

    monkeypatch.setattr(stub, "get_kernel", boom)

    with pytest.raises(ValueError, match="ghost"):
        harness_bridge.harness_name()


def test_adapter_reports_legacy_when_the_kernel_itself_is_broken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """适配层的兜底只为日志不炸：它不改变「哪条路在跑」，execute 仍会抛。"""

    def boom() -> str:
        raise RuntimeError("am_harness 不可用")

    monkeypatch.setattr(harness_bridge, "harness_name", boom)

    assert harness_adapter.harness_name() == harness_adapter.LEGACY


def test_missing_package_falls_back_to_legacy_name(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> object:
        raise RuntimeError("am_harness 不可用")

    monkeypatch.setattr(harness_bridge, "_load", boom)

    assert harness_adapter.harness_name() == "legacy"


def test_missing_package_raises_with_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(name: str, package: str | None = None) -> object:
        raise ImportError(f"No module named {name!r}")

    # 只替换桥接模块里的 importlib 名，不动全局 importlib。
    monkeypatch.setattr(harness_bridge, "importlib", SimpleNamespace(import_module=boom))

    with pytest.raises(RuntimeError, match="packages/py/contracts packages/py/harness"):
        asyncio.run(harness_bridge.execute(_StubCall()))


def test_default_kernel_is_langgraph_after_s3(monkeypatch: pytest.MonkeyPatch) -> None:
    """真注册表：S3 起 ``AM_KERNEL`` 未设就是 langgraph（legacy 只剩显式回退）。"""
    am_harness = pytest.importorskip("am_harness")
    monkeypatch.delenv("AM_KERNEL", raising=False)

    assert am_harness.kernel_name() == "langgraph"
    assert harness_bridge.harness_name() == "langgraph"
