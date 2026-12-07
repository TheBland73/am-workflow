"""Harness 实现注册表：一个进程只有一个执行内核，且没有开关。

D1（见 ``AGENTS.md`` §2）：执行内核只有一个。P1-4 把最后一个兼容开关
``AM_KERNEL`` 删掉之后，这里只剩两件事——「注册了哪些实现」和「取哪一个」。
没有环境变量、没有缺省回退、没有按 run 的灰度：那都是两套内核并存时期的产物。

写错不回落：内核是契约不是开关，取不到就抛 ``HarnessError``，让启动期与用例当场红，
而不是让一半 run 走另一套调度、把事故藏进一条 warning。
"""

from __future__ import annotations

from collections.abc import Callable

from am_contracts import Harness, HarnessError

__all__ = [
    "KERNEL",
    "available",
    "get_harness",
    "get_kernel",
    "kernel_name",
    "register",
]

#: 唯一的执行内核名。P1-4 起写死：想换内核得改代码 + 新增 ADR，不能靠环境变量。
KERNEL = "langgraph"

_FACTORIES: dict[str, Callable[[], Harness]] = {}


def register(name: str, factory: Callable[[], Harness]) -> None:
    """注册一个内核实现。重复注册同名会覆盖（便于测试替身）。"""
    _FACTORIES[name] = factory


def available() -> list[str]:
    """已注册的内核名（排序后），用于报错信息和运维自检。"""
    return sorted(_FACTORIES)


def kernel_name() -> str:
    """当前内核名。没有环境变量可读，也没有第二候选。"""
    return KERNEL


def get_harness(name: str | None = None) -> Harness:
    """按名字取内核实例；不给名字就是唯一内核 :data:`KERNEL`。"""
    key = name or kernel_name()
    if key not in _FACTORIES:
        raise HarnessError(
            f"harness {key!r} 未注册；可用：{available()}。"
            " 新实现需在 am_harness/__init__.py 里 register()。"
        )
    return _FACTORIES[key]()


def get_kernel() -> Harness:
    """产品路径唯一入口：构造唯一内核实例。"""
    return get_harness(kernel_name())
