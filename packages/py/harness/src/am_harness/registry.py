"""Harness 实现注册表：一个进程只有一个执行内核。

D1（见 ``AGENTS.md`` §2）：执行内核只有一个。所以这里只回答两件事——「注册了哪些
实现」和「现在用哪一个」，不再有按 run 的灰度：那是两套内核并存时期的产物，随 D1 一起
删除（决策记录见 ``docs/adr/0005``）。

``AM_KERNEL`` 决定进程内内核，缺省 ``langgraph``（P0-1 的 S3 已切；``legacy`` 只剩
显式回退，随 ``backend/app/engine/runners/`` 一起在 P1-3 删除）。写错不回落：内核是契约
不是开关，选不到就抛 ``HarnessError``，让启动期与用例当场红，而不是让一半 run 走另一套
调度、把事故藏进一条 warning。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping

from am_contracts import Harness, HarnessError

__all__ = [
    "DEFAULT_KERNEL",
    "KERNEL_ENV",
    "available",
    "get_harness",
    "get_kernel",
    "kernel_name",
    "register",
]

#: 决定进程内内核的环境变量。
KERNEL_ENV = "AM_KERNEL"

#: 缺省内核。P0-1 S3 起是 ``"langgraph"``；``legacy`` 只是显式回退开关。
DEFAULT_KERNEL = "langgraph"

_FACTORIES: dict[str, Callable[[], Harness]] = {}


def register(name: str, factory: Callable[[], Harness]) -> None:
    """注册一个内核实现。重复注册同名会覆盖（便于测试替身）。"""
    _FACTORIES[name] = factory


def available() -> list[str]:
    """已注册的内核名（排序后），用于报错信息和运维自检。"""
    return sorted(_FACTORIES)


def kernel_name(config: Mapping[str, str] | None = None) -> str:
    """当前内核名；``config`` 给了就优先读它，便于测试不碰 ``os.environ``。"""
    env = os.environ if config is None else config
    name = (env.get(KERNEL_ENV) or "").strip() or DEFAULT_KERNEL
    if name not in _FACTORIES:
        raise HarnessError(
            f"{KERNEL_ENV}={name!r} 不是已注册的执行内核；可用：{available()}。"
            " 内核是契约不是开关：选不到就报错，不回落。"
        )
    return name


def get_harness(name: str | None = None) -> Harness:
    """按名字取内核实例；不给名字就按 :func:`kernel_name` 解析。"""
    key = name or kernel_name()
    if key not in _FACTORIES:
        raise HarnessError(
            f"harness {key!r} 未注册；可用：{available()}。"
            " 新实现需在 am_harness/__init__.py 里 register()。"
        )
    return _FACTORIES[key]()


def get_kernel(config: Mapping[str, str] | None = None) -> Harness:
    """产品路径唯一入口：先解析 ``AM_KERNEL``，再构造实例。"""
    return get_harness(kernel_name(config))
