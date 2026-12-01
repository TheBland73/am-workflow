"""Harness 实现注册表。

只按名字取实现，不按条件分支。将来接 LangGraph 时，调用方一行不改。
"""

from __future__ import annotations

import os
from collections.abc import Callable

from am_contracts import Harness, HarnessError

__all__ = ["available", "get_harness", "register"]

_FACTORIES: dict[str, Callable[[], Harness]] = {}


def register(name: str, factory: Callable[[], Harness]) -> None:
    """注册一个 harness 实现。重复注册同名会覆盖（便于测试替身）。"""
    _FACTORIES[name] = factory


def available() -> list[str]:
    return sorted(_FACTORIES)


def get_harness(name: str | None = None) -> Harness:
    """按名字取 harness；默认读 ``AM_HARNESS``，缺省 ``legacy``。"""
    key = name or os.environ.get("AM_HARNESS", "legacy")
    if key not in _FACTORIES:
        raise HarnessError(
            f"harness {key!r} 未注册；可用：{available()}。"
            " 新实现需在 am_harness/__init__.py 里 register()。"
        )
    return _FACTORIES[key]()
