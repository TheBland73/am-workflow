"""编排器的生命周期。常量与 `_now()` 也在这里，其余模块从这里拿。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from app.db.base import session_scope
from app.db.models import Run

from .runtime import emit

TERMINAL = {"finished", "failed", "stopped"}

# 暂停位轮询间隔（秒）：暂停期间不空转烧 CPU，恢复 / 停止最迟一个间隔被看到。
PAUSE_POLL_S = 0.5


def _now() -> datetime:
    return datetime.now(UTC)

class BaseMixin:
    """生命周期：把 run 挂到协程上，以及停、关。"""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}
        self._running: set[str] = set()
        self._wake: set[str] = set()
        # 恢复流程的推迟接管：别的执行者心跳还新鲜时先不抢（见 RecoveryMixin）。
        self._deferred = False
        self._recheck: asyncio.Task | None = None

    def start(self, run_id: str) -> None:
        if run_id in self._running:
            self._wake.add(run_id)
            return
        self._running.add(run_id)
        task = asyncio.create_task(self._loop(run_id))
        self._tasks[run_id] = task

        def _cleanup(_t: asyncio.Task) -> None:
            self._running.discard(run_id)
            self._tasks.pop(run_id, None)
            if run_id in self._wake:
                self._wake.discard(run_id)
                self.start(run_id)

        task.add_done_callback(_cleanup)

    def kick(self, run_id: str) -> None:
        """门决策 / 人工编辑之后唤醒调度器。"""
        self.start(run_id)

    async def stop(self, run_id: str) -> None:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None:
                return
            run.status = "stopped"
        await emit(run_id, "run_stopped", None, {"reason": "用户停止"})
        task = self._tasks.get(run_id)
        if task and not task.done():
            task.cancel()

    async def shutdown(self) -> None:
        """进程退出：取消所有调度协程（不改变 run 状态）。"""
        for task in list(self._tasks.values()):
            if task and not task.done():
                task.cancel()
        if self._recheck is not None and not self._recheck.done():
            self._recheck.cancel()
        self._recheck = None
        self._tasks.clear()
        self._running.clear()
