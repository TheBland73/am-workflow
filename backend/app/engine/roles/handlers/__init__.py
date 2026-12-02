"""角色处理器注册表：把各模块的 ``HANDLERS`` 合并成一张表。

为什么要按模块拆：判定类角色（gates/reviews）与状态类角色（state）的依赖面完全不同，
放一个文件里会互相牵扯；但对外只暴露一个 ``REGISTRY``，runtime 不关心实现在哪个模块。

装载策略：**模块级容错**。某个模块导入失败时不让整张表塌掉——把错误记进
``LOAD_ERRORS``，其余角色的节点照跑；少一个 handler 只会在真用到该角色时报
"该角色没有落地实现"，而不是所有角色一起不可用。
"""

from __future__ import annotations

import importlib
from collections.abc import Awaitable, Callable

from app.engine.roles.spec import RoleContext, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# 装载顺序即覆盖优先级：先注册者优先（同键后注册的不会覆盖）。
_MODULES: tuple[str, ...] = ("control", "gates", "generic", "reviews", "state")

LOAD_ERRORS: dict[str, str] = {}


def _load() -> dict[str, Handler]:
    registry: dict[str, Handler] = {}
    for name in _MODULES:
        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except ImportError as exc:  # 模块还没落地：记下来，别的角色照常可用
            LOAD_ERRORS[name] = str(exc)
            continue
        handlers = getattr(module, "HANDLERS", None) or {}
        for role_key, handler in handlers.items():
            registry.setdefault(str(role_key), handler)
    return registry


REGISTRY: dict[str, Handler] = _load()


def handler_count() -> dict[str, int]:
    """按模块数一遍注册了多少角色（给自检与 API 用）。"""
    counts: dict[str, int] = {}
    for name in _MODULES:
        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except ImportError:
            counts[name] = 0
            continue
        counts[name] = len(getattr(module, "HANDLERS", None) or {})
    return counts


__all__ = ["LOAD_ERRORS", "REGISTRY", "Handler", "handler_count"]
