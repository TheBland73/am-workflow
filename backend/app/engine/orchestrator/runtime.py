"""被测试打桩在 `app.engine.orchestrator` 上的名字，统一从这里转发。

`tests/test_meeting_checkpoints.py` 打桩 `app.engine.orchestrator.emit`，
`tests/test_durability.py` 打桩 `execute_node`，`tests/test_run_pause.py` 打桩
`PAUSE_POLL_S`——子模块直接 import 会让补丁失效，所以延迟到调用期按包入口取名字。
"""

from __future__ import annotations

from typing import Any


def dep(name: str) -> Any:
    """取 `app.engine.orchestrator` 上的同名属性（每次调用都重取，打桩即时生效）。"""
    from app.engine import orchestrator as pkg

    return getattr(pkg, name)


def emit(*args: Any, **kwargs: Any) -> Any:
    return dep("emit")(*args, **kwargs)


async def execute_node(ctx: Any) -> Any:
    return await dep("execute_node")(ctx)


def pause_poll_s() -> float:
    return dep("PAUSE_POLL_S")
