"""断点恢复。"""

from __future__ import annotations

from app.db.base import session_scope
from app.db.models import Gate, Node, NodeAttempt, Run

from .base import _now
from .runtime import emit


class RecoveryMixin:
    """断点恢复：进程重启后把没跑完的 run 拉起来。"""

    async def recover(self) -> None:
        """W1 必做：进程重启后恢复挂起/运行中的 run（不改变待决门）。"""
        with session_scope() as s:
            runs = [
                (r.id, r.status)
                for r in s.query(Run).filter(Run.status.in_(["created", "running", "waiting_human"])).all()
            ]
        for run_id, status in runs:
            reset = 0
            with session_scope() as s:
                for row in (
                    s.query(NodeAttempt)
                    .join(Node, Node.id == NodeAttempt.node_id)
                    .filter(Node.run_id == run_id, NodeAttempt.status == "running")
                    .all()
                ):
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
