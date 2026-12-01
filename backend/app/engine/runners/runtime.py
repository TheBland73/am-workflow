"""补丁转发层：让子模块调用落在包属性上。

`backend/tests/test_group_meetings_chain.py:101`、`backend/tests/test_run_config.py`
等用例写的是 ``monkeypatch.setattr(runners, "run_agent", fake)``——补丁打在包
``app.engine.runners`` 的命名空间。拆分后真正调用点在 ``dev.py`` / ``docs_agent.py``
/ ``review.py``，它们各自 ``from ... import run_agent`` 时补丁就看不见了（现象是
用例静默走真 Agent，或 ``AttributeError: module 'app.engine.runners' has no
attribute 'run_agent'``）。这里每次调用回包上取名字，补丁因此生效。
"""

from __future__ import annotations

from typing import Any


def _pkg() -> Any:
    from app.engine import runners

    return runners


async def run_agent(*args: Any, **kwargs: Any) -> Any:
    """转调包上的 ``run_agent``（可能已被用例替换）。"""
    return await getattr(_pkg(), "run_agent")(*args, **kwargs)
