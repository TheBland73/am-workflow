"""断点恢复。"""

from __future__ import annotations

import asyncio
import logging

from app.config import settings
from app.db.base import session_scope
from app.db.models import Gate, Node, NodeAttempt, Run

from .base import _now
from .resume import plan_recovery_resume, resume_enabled
from .runtime import emit

log = logging.getLogger("am-workflow.recovery")


class RecoveryMixin:
    """断点恢复：进程重启后把没跑完的 run 拉起来。"""

    async def recover(self) -> None:
        """W1 必做：进程重启后恢复挂起/运行中的 run（不改变待决门）。

        有节点带着新鲜心跳还在跑，说明这个 run 归另一个活着的执行者所有（旧进程没退干净、
        或者两个实例同时起来）。这时既不能作废它的 attempt，也不能再起第二个调度器：那会把
        同一步骤并行跑两遍，两边抢着改同一批节点。接管推迟到心跳过期之后。
        """
        with session_scope() as s:
            runs = [
                (r.id, r.status)
                for r in s.query(Run).filter(Run.status.in_(["created", "running", "waiting_human"])).all()
            ]
        self._deferred = False
        for run_id, status in runs:
            # 还在跑的：既不判死也不抢调度权，等心跳过期再说。
            if self._has_live_attempt(run_id):
                log.info("恢复：运行 %s 仍被其他执行者持有（在跑节点 %s），推迟接管",
                         run_id, ",".join(self._live_node_keys(run_id)))
                self._deferred = True
                continue
            reset = 0
            resume_points = []
            with session_scope() as s:
                for row in (
                    s.query(NodeAttempt)
                    .join(Node, Node.id == NodeAttempt.node_id)
                    .filter(Node.run_id == run_id, NodeAttempt.status == "running")
                    .all()
                ):
                    # 续跑开关打开时，先读 journal 算出断点（未完成条目置 abandoned），
                    # 再把 attempt 判死；新 attempt 由调度器按 attempt_no+1 创建。
                    if resume_enabled():
                        point = plan_recovery_resume(s, row)
                        if point is not None:
                            resume_points.append(point)
                    row.status = "failed"
                    row.error = "进程重启，未回执的 attempt 作废"
                    row.finished_at = _now()
                for node in s.query(Node).filter(Node.run_id == run_id, Node.status == "running").all():
                    node.status = "pending"
                    reset += 1
            # 被取消的运行（节点已回到待调度、没有 running 节点）也要留一条恢复事件：
            # 它同样是"进程重启后由恢复流程重新拉起"，下游要靠这个事件确认恢复发生过。
            if reset or status == "running":
                await emit(run_id, "run_recovered", None,
                           {"reset_nodes": reset, "status": status})
            # 断点续跑事件在「重建上下文」前发出：载荷是恢复流程算出的断点摘要。
            # 真正的消息重放发生在 run_agent 拿到新 attempt 之后（见 resume.py）。
            for point in resume_points:
                await emit(run_id, "run_resumed", point.node_id, {
                    "resumed_from_step": point.resumed_from_step,
                    "replayed_items": point.replayed_items,
                    "dropped_items": point.dropped_items,
                    "attempt_no": point.attempt_no,
                })
            if status == "waiting_human":
                with session_scope() as s:
                    open_gate = (
                        s.query(Gate)
                        .filter(Gate.run_id == run_id, Gate.status == "open")
                        .first()
                    )
                    waiting = (
                        s.query(Node)
                        .filter(Node.run_id == run_id, Node.status == "waiting_human")
                        .order_by(Node.order_index.asc())
                        .first()
                    )
                if open_gate is None and waiting is not None:
                    from app.engine.gates import request_gate

                    request_gate(run_id, waiting.id, feedback=(waiting.config_json or {}).get("feedback"))
                continue
            self.start(run_id)
        if self._deferred:
            self._schedule_recheck()

    def _schedule_recheck(self) -> None:
        """还没接手的运行先等着，心跳过期后再看一次（只保留一个待执行的复检）。"""
        if self._recheck is not None and not self._recheck.done():
            return
        self._recheck = asyncio.create_task(self._recover_later())

    async def _recover_later(self) -> None:
        """等一个过期窗口再扫一遍：执行者还活着就继续等，它没了才接管。"""
        interval = max(1.0, float(settings.attempt_stale_s)) + 1.0
        while True:
            await asyncio.sleep(interval)
            await self.recover()
            if not self._deferred:
                return
