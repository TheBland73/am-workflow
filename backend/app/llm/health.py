"""供应商健康记忆（进程内、按 base_url 记）。

连接级失败（连不上、连接超时）说明那个地址后面根本没有在服务：这种失败重试没用，
还会把整场会议拖成「一直转圈」。这里给失联的供应商打一个带冷却期的标记，
让 `pool.role_model_candidates()` 把它的模型排到能连上的模型之后——下一位角色开口时
自动换用可用供应商，而不是对着同一个死地址再磕一次。

只记在内存里：进程重启即清空，冷却期到点自己过期；测试用 `reset()` 归零。
"""
from __future__ import annotations

import time

# 冷却期：够长到撑过一次重试与编排器的退避，又不至于把人手动修好的供应商挡住太久。
COOLDOWN_S = 120.0

_down: dict[str, float] = {}


def _key(base_url: str | None) -> str:
    return (base_url or "").strip().rstrip("/").lower()


def mark_down(base_url: str | None, seconds: float = COOLDOWN_S) -> None:
    """记下这个地址连不上；seconds 后可再试。空地址不记（没配置就没有可怪的对象）。"""
    key = _key(base_url)
    if key:
        _down[key] = time.monotonic() + max(0.0, seconds)


def mark_ok(base_url: str | None) -> None:
    """这个地址刚刚成功过一次：清掉失联标记，它立刻回到正常优先级。"""
    _down.pop(_key(base_url), None)


def is_down(base_url: str | None, now: float | None = None) -> bool:
    """这个地址是否仍在冷却期内。过期即清，调用方不必自己判时间。"""
    key = _key(base_url)
    until = _down.get(key)
    if until is None:
        return False
    if (now if now is not None else time.monotonic()) >= until:
        _down.pop(key, None)
        return False
    return True


def reset() -> None:
    """清空全部标记（测试用）。"""
    _down.clear()
