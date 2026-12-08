"""Harness 实现注册表。

只按名字取实现，不按条件分支。将来接 LangGraph 时，调用方一行不改。

第二层是 run 级灰度：进程级 ``AM_HARNESS`` 决定默认实现，``AM_HARNESS_ROLLOUT``
决定「某个 run 要不要先走新实现」。灰度是**开关**，不是契约：写坏、选中的实现
缺依赖，都只记 warning 并回落——生产请求不能因为开关写错而失败。
"""

from __future__ import annotations

import hashlib
import math
import os
import warnings
from collections.abc import Callable, Mapping

from am_contracts import Harness, HarnessError

__all__ = ["available", "get_harness", "harness_for_run", "register"]

_FACTORIES: dict[str, Callable[[], Harness]] = {}

_ROLLOUT_ENV = "AM_HARNESS_ROLLOUT"
_DEFAULT_ENV = "AM_HARNESS"


def register(name: str, factory: Callable[[], Harness]) -> None:
    """注册一个 harness 实现。重复注册同名会覆盖（便于测试替身）。"""
    _FACTORIES[name] = factory


def available() -> list[str]:
    return sorted(_FACTORIES)


def get_harness(name: str | None = None) -> Harness:
    """按名字取 harness；默认读 ``AM_HARNESS``，缺省 ``legacy``。"""
    key = name or os.environ.get(_DEFAULT_ENV, "legacy")
    if key not in _FACTORIES:
        raise HarnessError(
            f"harness {key!r} 未注册；可用：{available()}。"
            " 新实现需在 am_harness/__init__.py 里 register()。"
        )
    return _FACTORIES[key]()


def harness_for_run(run_id: str, *, config: Mapping[str, str] | None = None) -> Harness:
    """按 run 级灰度选实现；同一 ``run_id`` 永远得到同一答案。

    ``AM_HARNESS_ROLLOUT`` 形如 ``langgraph:0.2``（实现名:比例，比例 0–1）：

    - 未设、写坏、比例 ``<= 0`` → 进程级 ``AM_HARNESS``（缺省 ``legacy``）；
    - 比例 ``>= 1`` → 指定实现；
    - 否则按 ``sha256(run_id)`` 前 4 字节分桶，桶值 ``< 比例`` 才走指定实现。

    分桶**不用**内置 ``hash()``：它带进程级随机盐，重启就换答案，灰度和双跑对账
    都会失去可复现性。选中的实现不可用（典型是没装 langgraph）时只记 warning
    并回落 legacy，不抛 ``HarnessError``——灰度开关不该让生产请求失败。
    """
    env = os.environ if config is None else config
    raw = (env.get(_ROLLOUT_ENV) or "").strip()
    if not raw:
        return _process_default(env)

    name, ratio = _parse_rollout(raw)
    if name is None or ratio is None:
        warnings.warn(
            f"{_ROLLOUT_ENV}={raw!r} 解析失败（应为 实现名:比例），回落进程级 {_DEFAULT_ENV}",
            RuntimeWarning,
            stacklevel=2,
        )
        return _process_default(env)
    if ratio <= 0:
        return _process_default(env)
    if ratio < 1 and _bucket(run_id) >= ratio:
        return _process_default(env)

    try:
        return get_harness(name)
    except HarnessError as exc:
        warnings.warn(
            f"{_ROLLOUT_ENV} 选中的 harness {name!r} 不可用（{exc}），"
            f"run_id={run_id!r} 回落 legacy",
            RuntimeWarning,
            stacklevel=2,
        )
    try:
        return _process_default(env)
    except HarnessError:
        return get_harness("legacy")


def _process_default(env: Mapping[str, str]) -> Harness:
    """进程级默认实现；``config`` 给了就优先读它，便于测试不碰 os.environ。"""
    return get_harness(env.get(_DEFAULT_ENV) or "legacy")


def _parse_rollout(raw: str) -> tuple[str | None, float | None]:
    """``"impl:0.2"`` → ``("impl", 0.2)``；格式不对返回 ``(None, None)``。"""
    name, sep, ratio_text = raw.rpartition(":")
    name = name.strip()
    if not sep or not name:
        return None, None
    try:
        ratio = float(ratio_text)
    except ValueError:
        return None, None
    if not math.isfinite(ratio):
        return None, None
    return name, ratio


def _bucket(run_id: str) -> float:
    """把 run_id 稳定映射到 ``[0, 1)``：sha256 前 4 字节 / 2**32。"""
    digest = hashlib.sha256(run_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 2**32
