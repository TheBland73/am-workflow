"""外部 agent 适配器注册表（P1-5）。

选择由 ``HARNESS_PROVIDER`` 定：``pi``（缺省）/ ``mock``。**未知值直接报错，不回落**——
与 ``AM_KERNEL`` 同一套立场：内核/执行者是契约，不是可以悄悄降级的开关。
回滚手段是显式换值（``HARNESS_PROVIDER=mock``），不是让系统猜。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping

from am_contracts.harness import HarnessError, TaskHarness
from am_harness.providers.mock import MockProvider
from am_harness.providers.pi import PiProvider

__all__ = [
    "DEFAULT_PROVIDER",
    "PROVIDER_ENV",
    "available",
    "get_provider",
    "provider_name",
    "register",
]

PROVIDER_ENV = "HARNESS_PROVIDER"
DEFAULT_PROVIDER = "pi"

_FACTORIES: dict[str, Callable[[], TaskHarness]] = {
    "pi": PiProvider,
    "mock": MockProvider,
}


def register(name: str, factory: Callable[[], TaskHarness]) -> None:
    """登记一个 provider 工厂（无参，便于测试替身）。"""
    _FACTORIES[name] = factory


def available() -> list[str]:
    """已注册的 provider 名（排好序，便于报错信息稳定）。"""
    return sorted(_FACTORIES)


def provider_name(config: Mapping[str, str] | None = None) -> str:
    """解析当前该用哪个 provider。

    ``config`` 只是替身（用例用它隔离 ``os.environ``），产品路径永远走环境变量。
    """
    env = config if config is not None else os.environ
    name = (env.get(PROVIDER_ENV) or DEFAULT_PROVIDER).strip()
    if name not in _FACTORIES:
        raise HarnessError(
            f"{PROVIDER_ENV}={name!r} 不是已注册的 agent provider；可用：{available()}。 "
            "执行者是契约不是开关：选不到就报错，不回落。"
        )
    return name


def get_provider(
    name: str | None = None, config: Mapping[str, str] | None = None
) -> TaskHarness:
    """按名字取一个 provider 实例；``name`` 为空时读 ``HARNESS_PROVIDER``。"""
    key = (name or provider_name(config)).strip()
    factory = _FACTORIES.get(key)
    if factory is None:
        raise HarnessError(
            f"provider {key!r} 未注册；可用：{available()}。"
        )
    return factory()
