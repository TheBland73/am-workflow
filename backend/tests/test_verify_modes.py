"""VERIFY 节点的 ``config.mode`` 分派（P1-2 / P1-3 / P2-2 的接线层）。

发布打包、验收映射、安卓构建三件事各有自己的实现模块，``runners/verify.py`` 只负责
「按 mode 找到入口并调用」。这里锁死三件事：

1. 三条路由真的指向约定的模块与函数名；
2. 未知 mode 硬失败，不会退化成「当成普通验证命令去跑」；
3. 实现模块缺失/入口缺失时给出可读的 fatal 错误，而不是 ImportError 冒泡。
"""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from app.engine.runners import base as base_mod
from app.engine.runners.verify import (
    _MODE_TARGETS,
    _run_mode,
    _run_verify,
)

pytestmark = pytest.mark.asyncio


def _ctx(**config: Any) -> base_mod.NodeContext:
    """最小 NodeContext：分派只看 ``config.mode``，其余字段仅需存在。"""
    return base_mod.NodeContext(
        run_id="run-modes",
        node_id=7,
        node_key="package",
        type="VERIFY",
        name="发布打包",
        phase="execution",
        config={"type_key": "verify.command", **config},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )


def _fake_module(monkeypatch: pytest.MonkeyPatch, name: str, **attrs: Any) -> types.ModuleType:
    """把 ``name`` 换成一个假模块：分派层的延迟 import 会拿到它。"""
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


async def test_mode_targets_are_the_agreed_contract():
    """路由表是跨模块契约：改了名字等于改了别人的入口。"""
    assert _MODE_TARGETS == {
        "release_package": ("app.engine.release", "run_package"),
        "build_android": ("app.engine.android", "run_build"),
        "acceptance_map": ("app.engine.acceptance", "run_map"),
    }


@pytest.mark.parametrize("mode", ["release_package", "build_android", "acceptance_map"])
async def test_each_mode_reaches_its_runner(mode: str, monkeypatch: pytest.MonkeyPatch):
    """每个 mode 都调用到约定模块里的约定函数，并把结果原样返回。"""
    module_name, func_name = _MODE_TARGETS[mode]
    seen: list[base_mod.NodeContext] = []

    async def runner(ctx: base_mod.NodeContext) -> dict:
        seen.append(ctx)
        return {"summary": f"{mode} 已执行", "mode": mode}

    _fake_module(monkeypatch, module_name, **{func_name: runner})
    ctx = _ctx(mode=mode)

    result = await _run_verify(ctx)

    assert result == {"summary": f"{mode} 已执行", "mode": mode}
    assert seen == [ctx]


async def test_unknown_mode_is_fatal(monkeypatch: pytest.MonkeyPatch):
    """未知 mode 直接硬失败：不许落回「按工作区探测命令」那条普通路径。"""
    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(mode="does_not_exist"))

    assert "未知节点模式：does_not_exist" in str(exc.value)
    assert exc.value.fatal is True


async def test_missing_module_reports_readable_error(monkeypatch: pytest.MonkeyPatch):
    """实现模块还没落地时，报错要说明「哪个 mode 的实现不可用」。"""
    monkeypatch.setitem(sys.modules, "app.engine.release", None)

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_mode(_ctx(), "release_package")

    message = str(exc.value)
    assert message.startswith("节点模式 release_package 的实现不可用：")
    assert exc.value.fatal is True


async def test_missing_entry_function_reports_readable_error(monkeypatch: pytest.MonkeyPatch):
    """模块在、入口函数名不对，同样算实现不可用（不能静默返回 None）。"""
    _fake_module(monkeypatch, "app.engine.android")

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_mode(_ctx(), "build_android")

    assert "节点模式 build_android 的实现不可用：" in str(exc.value)
    assert "run_build" in str(exc.value)
    assert exc.value.fatal is True


async def test_runner_error_propagates_unwrapped(monkeypatch: pytest.MonkeyPatch):
    """实现自己的失败要原样冒泡：被包成「实现不可用」会掩盖真实原因。"""

    async def runner(ctx: base_mod.NodeContext) -> dict:
        raise base_mod.NodeFailureError("构建失败：gradlew 退出码 1", fatal=True)

    _fake_module(monkeypatch, "app.engine.android", run_build=runner)

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(mode="build_android"))

    assert str(exc.value) == "构建失败：gradlew 退出码 1"
