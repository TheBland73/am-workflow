"""执行内核的桥接入口：把「取内核 + 执行/恢复」摆到后端能调的位置。

内核由 ``AM_KERNEL`` 决定（``am_harness.registry.get_kernel``），进程内只有一个；
P0-1 之后没有按 run 的灰度，双跑只是测试里的对账尺，产品路径上不存在第二个内核。

为什么要按 run 缓存实例：``execute`` 与 ``resume`` 必须落在同一个实例上，才能找到
内核自己记的待决门；注册表每次调用都新建实例，所以「一个 run 一个实例」由这一层负责，
run 结束后调 ``forget(run_id)``。

``am_harness`` 惰性导入：backend 的默认依赖里没有它；没装时只有真正调用桥接才会
得到带安装命令的 ``RuntimeError``，不影响应用启动与其余用例。
"""

from __future__ import annotations

import importlib
from typing import Any

__all__ = ["execute", "forget", "harness_name", "resume"]

_INSTALL_HINT = (
    "am_harness 不可用：在仓库根目录执行 "
    "`pip install -e packages/py/contracts packages/py/harness`（pip 换成 uv pip 亦可）。"
)

# run_id -> 内核实例。只在事件循环线程里读写，够用；接线时若跨线程调用需加锁。
_HARNESSES: dict[str, Any] = {}


def _load() -> Any:
    """惰性导入 am_harness；缺包时抛带安装命令的 RuntimeError。"""
    try:
        return importlib.import_module("am_harness")
    except ImportError as exc:
        raise RuntimeError(f"{_INSTALL_HINT} 原始错误：{exc}") from exc


def harness_name() -> str:
    """当前内核名，给日志与调度看。

    这里不吞异常：内核选不到必须冒到调用方（调度层按 ``legacy`` 兜底只为日志不炸，
    见 ``harness_adapter.harness_name``），免得「选了新内核但实际走老路」静默发生。
    """
    return str(_ensure_kernel().get_kernel().name)


async def execute(call: Any) -> Any:
    """跑一个节点尝试，返回 ``NodeResult``（契约见 ``am_contracts.harness``）。"""
    kernel = _kernel_for(str(call.run_id))
    return await kernel.execute(call)


async def resume(run_id: str, decision: Any) -> None:
    """把人工裁决交回同一个 run 的内核实例。"""
    await _kernel_for(run_id).resume(run_id, decision)


def forget(run_id: str) -> None:
    """run 结束后丢掉实例：内核的检查点默认在内存，留着会随 run 数增长。"""
    _HARNESSES.pop(run_id, None)


def _ensure_kernel() -> Any:
    """取内核前先装唯一装配点：装配幂等，谁先用谁触发（后端首节点、后台任务、用例都一样）。"""
    from app.engine import kernel_entry

    kernel_entry.install()
    return _load()


def _kernel_for(run_id: str) -> Any:
    cached = _HARNESSES.get(run_id)
    if cached is not None:
        return cached
    kernel = _ensure_kernel().get_kernel()
    _HARNESSES[run_id] = kernel
    return kernel
