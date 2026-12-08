"""``harness_bridge`` 的转发与回落用例。

用桩模块替换 ``harness_bridge._load``：不装 langgraph、不碰真内核。
灰度比例 0 / 缺实现的回落另由 ``packages/py/harness/tests/test_registry_rollout.py``
从注册表层钉住，这里只验桥接层没把异常漏出去。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from app.engine import harness_bridge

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
        self.selected: list[str] = []

    def harness_for_run(self, run_id: str) -> _StubHarness:
        self.selected.append(run_id)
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
    assert stub.selected == ["r1"]


def test_resume_forwards_to_the_same_instance(stub: _StubModule) -> None:
    asyncio.run(harness_bridge.execute(_StubCall()))
    decision = object()

    asyncio.run(harness_bridge.resume("r1", decision))

    assert stub.harness.resumed == [("r1", decision)]
    assert stub.selected == ["r1"]  # 命中缓存，没有重新选实现


def test_forget_releases_the_cached_instance(stub: _StubModule) -> None:
    asyncio.run(harness_bridge.execute(_StubCall()))
    harness_bridge.forget("r1")

    asyncio.run(harness_bridge.execute(_StubCall()))

    assert stub.selected == ["r1", "r1"]


## 名字与回落 ----------------------------------------------------------------


def test_harness_name_comes_from_selected_harness(stub: _StubModule) -> None:
    assert harness_bridge.harness_name_for_run("r1") == "stub"


def test_missing_package_falls_back_to_legacy_name(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> object:
        raise RuntimeError("am_harness 不可用")

    monkeypatch.setattr(harness_bridge, "_load", boom)

    assert harness_bridge.harness_name_for_run("r1") == "legacy"


def test_missing_package_raises_with_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(name: str, package: str | None = None) -> object:
        raise ImportError(f"No module named {name!r}")

    # 只替换桥接模块里的 importlib 名，不动全局 importlib。
    monkeypatch.setattr(harness_bridge, "importlib", SimpleNamespace(import_module=boom))

    with pytest.raises(RuntimeError, match="packages/py/contracts packages/py/harness"):
        asyncio.run(harness_bridge.execute(_StubCall()))


def test_selection_error_falls_back_to_legacy_name(
    stub: _StubModule, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(run_id: str) -> object:
        raise ValueError(f"坏的灰度配置：{run_id}")

    monkeypatch.setattr(stub, "harness_for_run", boom)

    assert harness_bridge.harness_name_for_run("r1") == "legacy"


def test_rollout_zero_uses_process_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """灰度比例 0 时走进程级 ``AM_HARNESS``（真注册表，不碰 langgraph）。"""
    am_harness = pytest.importorskip("am_harness")
    if not hasattr(am_harness, "harness_for_run"):
        pytest.skip("已安装的 am_harness 还没有 harness_for_run（先按本分支重装）")
    monkeypatch.setenv("AM_HARNESS_ROLLOUT", "langgraph:0")
    monkeypatch.setenv("AM_HARNESS", "legacy")

    assert harness_bridge.harness_name_for_run("run-1") == "legacy"
