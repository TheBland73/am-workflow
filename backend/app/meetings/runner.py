"""组会推进：每轮一个发言人，串行推进；暂停/单步/结束都在轮次边界生效。

为什么不做成「一次请求跑完整场」：人对谈的介入点就在两轮之间。把循环放在
后台任务里，接口只负责改状态，STOP 在产品语义上是「收口」，取消只用于异常。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from app.db.base import session_scope
from app.db.models import Meeting
from app.meetings import events as meeting_events
from app.meetings import service

# 进程启动时刻：recover 用它区分「上一条命的孤儿任务」和「本条命自己刚拉起的任务」。
_BOOT_AT = datetime.now(timezone.utc)


class MeetingRunner:
    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}

    def is_running(self, meeting_id: str) -> bool:
        task = self._tasks.get(meeting_id)
        return bool(task and not task.done())

    def start(self, meeting_id: str) -> bool:
        """在当前事件循环上挂一个推进任务；由 async 端点调用。

        同步端点（Starlette 线程池）没有正在运行的 loop，直接返回 False，
        让调用方按「没有挂上」处理，而不是悄悄起一个跨线程任务。
        """
        if self.is_running(meeting_id):
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        task = loop.create_task(self._loop(meeting_id))
        self._tasks[meeting_id] = task
        return True

    async def stop(self, meeting_id: str, *, reason: str = "stopped") -> None:
        task = self._tasks.pop(meeting_id, None)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - 后台任务的异常已经写过事件
                pass
        changed = False
        with session_scope() as s:
            row = s.get(Meeting, meeting_id)
            if row is not None and row.status == "running":
                row.status = "paused"
                changed = True
        # emit 自己开 session，必须放在 with 之外（连接池只有 1 条连接）
        if changed:
            meeting_events.emit(meeting_id, "meeting_paused", {"reason": reason})

    async def _loop(self, meeting_id: str) -> None:
        try:
            while True:
                with session_scope() as s:
                    row = s.get(Meeting, meeting_id)
                    if row is None:
                        return
                    status = row.status
                    single_step = row.single_step
                    turns = row.turns_used
                    max_turns = row.max_turns
                    tokens = row.tokens_in + row.tokens_out
                    budget = row.budget_tokens
                if status != "running":
                    return
                if turns >= max_turns:
                    service.finish_meeting(meeting_id, reason="达到轮次上限")
                    return
                if tokens >= budget:
                    service.finish_meeting(meeting_id, reason="token 预算用尽")
                    return
                try:
                    result = await service.run_turn(meeting_id)
                except service.MeetingError:
                    return
                except Exception as exc:  # noqa: BLE001 - 后台任务必须留痕
                    service._fail(meeting_id, f"组会推进异常：{exc}")
                    return
                if result.get("skipped"):
                    if result.get("reason") == "达到轮次上限":
                        service.finish_meeting(meeting_id, reason="达到轮次上限")
                    return
                if single_step:
                    service.set_status(meeting_id, "paused", reason="single_step")
                    return
        except asyncio.CancelledError:
            raise
        finally:
            self._tasks.pop(meeting_id, None)

    def recover(self) -> int:
        """进程重启：把 running 但没人跑的组会改成 paused，等人决定要不要继续。

        只收「本进程启动之前就在跑」的那些：同进程内刚 arm 过、正在测试或刚点过
        继续的组会，更新时间晚于进程启动时刻，不能被误判成孤儿。
        """
        fixed: list[str] = []
        with session_scope() as s:
            rows = s.query(Meeting).filter(Meeting.status == "running").all()
            for row in rows:
                if self.is_running(row.id):
                    continue
                updated = row.updated_at
                if updated is not None:
                    if updated.tzinfo is None:
                        updated = updated.replace(tzinfo=timezone.utc)
                    if updated >= _BOOT_AT:
                        continue
                row.status = "paused"
                fixed.append(row.id)
        for meeting_id in fixed:
            meeting_events.emit(meeting_id, "meeting_paused",
                               {"reason": "进程重启，等待人工继续"})
        return len(fixed)


runner = MeetingRunner()
