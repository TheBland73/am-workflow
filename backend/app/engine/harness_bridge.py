"""Harness 桥接入口：把「按 run 选实现 + 执行/恢复」摆到后端能调的位置。

这一步只摆入口，不改调度：``backend/app/engine/orchestrator/`` 与 ``runners/`` 的
调用路径一行未动，接线是下一步。三个入口都按 run 走
``am_harness.registry.harness_for_run``，也就是 ``AM_HARNESS_ROLLOUT`` 灰度；
灰度写坏或选中的实现缺依赖时由注册表自己回落 legacy（见
``packages/py/harness/src/am_harness/registry.py``）。

为什么要按 run 缓存实例：``execute`` 与 ``resume`` 必须落在同一个实例上，才能找到
``LangGraphHarness`` 的待决门（``_pending_store``）；注册表每次 ``get_harness`` 都
新建实例，所以「一个 run 一个实例」由桥接层负责，run 结束后调 ``forget(run_id)``。

``am_harness`` 惰性导入：backend 的默认依赖里没有它；没装时只有真正调用桥接才会
得到带安装命令的 ``RuntimeError``，不影响应用启动与其余用例。
"""

from __future__ import annotations

import importlib
from typing import Any

__all__ = ["execute", "forget", "harness_name_for_run", "resume"]

_INSTALL_HINT = (
    "am_harness 不可用：在仓库根目录执行 "
    "`pip install -e packages/py/contracts packages/py/harness`（pip 换成 uv pip 亦可）。"
)

# run_id -> harness 实例。只在事件循环线程里读写，够用；接线时若跨线程调用需加锁。
_HARNESSES: dict[str, Any] = {}


def _load() -> Any:
    """惰性导入 am_harness；缺包时抛带安装命令的 RuntimeError。"""
    try:
        return importlib.import_module("am_harness")
    except ImportError as exc:
        raise RuntimeError(f"{_INSTALL_HINT} 原始错误：{exc}") from exc


def harness_name_for_run(run_id: str) -> str:
    """给日志/调度看的实现名；任何异常都回落 ``legacy``。"""
    try:
        return str(_load().harness_for_run(run_id).name)
    except Exception:  # 灰度是开关不是契约：读不到就按 legacy 处理
        return "legacy"


async def execute(call: Any) -> Any:
    """跑一个节点尝试，返回 ``NodeResult``（契约见 ``am_contracts.harness``）。"""
    harness = _harness_for_run(str(call.run_id))
    return await harness.execute(call)


async def resume(run_id: str, decision: Any) -> None:
    """把人工裁决交回同一个 run 的 harness 实例。"""
    harness = _harness_for_run(run_id)
    await harness.resume(run_id, decision)


def forget(run_id: str) -> None:
    """run 结束后丢掉实例：LangGraph 的检查点默认在内存，留着会随 run 数增长。"""
    _HARNESSES.pop(run_id, None)


def _harness_for_run(run_id: str) -> Any:
    cached = _HARNESSES.get(run_id)
    if cached is not None:
        return cached
    harness = _load().harness_for_run(run_id)
    _HARNESSES[run_id] = harness
    return harness
