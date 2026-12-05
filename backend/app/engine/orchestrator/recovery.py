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
            # P0-5：重置完再问一次「工作区变没变」——没变过的节点直接复用上次结果，不重跑。
            await self._reuse_unchanged_nodes(run_id)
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
                if open_gate is not None:
                    continue
                if waiting is not None:
                    # 节点还在等人，门却没了（崩溃在开门之前）：补一扇带类型的门，
                    # 否则这个运行会一直挂在 waiting_human 上没人知道该点什么。
                    from app.engine.gates import request_gate

                    feedback = str((waiting.config_json or {}).get("feedback") or "")
                    request_gate(
                        run_id, waiting.id, feedback=feedback, kind="escalation",
                        payload={
                            "title": f"{waiting.name}：需要你决定",
                            "description": feedback,
                            "feedback": feedback,
                            "targets": [waiting.node_key],
                        },
                    )
                    continue
                # 门已在崩溃前被裁决、节点也回到了待调度：继续推进，别让运行永远挂着。
                self.start(run_id)
                continue
            self.start(run_id)

    async def _reuse_unchanged_nodes(self, run_id: str) -> int:
        """重启后把「工作区自上次成功起没再变过」的节点标回完成，返回复用个数。

        只有写过 checkpoint 的节点（当前是 dev 类节点，见 ``runners/dev.py``）才可能命中：
        文档/评审节点与历史数据上没有摘要，``reusable_checkpoint`` 一律返回 None，行为与
        接 P0-5 之前一致。复用不消耗 attempt 预算，也不重跑 Agent。
        """
        from app.engine import checkpoint
        from app.engine.runners.base import NodeContext
        from app.engine.runners.common import _mark_task

        with session_scope() as s:
            rows = (
                s.query(Node)
                .filter(Node.run_id == run_id, Node.status.in_(["pending", "failed"]))
                .order_by(Node.order_index.asc(), Node.id.asc())
                .all()
            )
            contexts = [
                NodeContext(
                    run_id=run_id, node_id=row.id, node_key=row.node_key, type=row.type,
                    name=row.name, phase=row.phase, config=dict(row.config_json or {}),
                    assignee=dict(row.assignee_json or {}), attempt_id=0, attempt_no=0,
                )
                for row in rows
            ]
        reused = 0
        for ctx in contexts:
            data = checkpoint.reusable_checkpoint(ctx)
            if data is None:
                continue
            self._update_node(
                ctx.node_id, status="done", clear_feedback=True,
                drop=["retry_at", "retry_count"],
            )
            task_uid = str((ctx.config or {}).get("task_uid") or "")
            if task_uid:
                # 复用等于承认那次成功：任务行/文档里的执行态要跟着回到 done，否则列表一直挂着。
                _mark_task(run_id, task_uid, "done")
            reused += 1
            await emit(run_id, "node_reused", ctx.node_id, {
                "node_key": ctx.node_key,
                "attempt": int(data.get("attempt_no") or 0),
                "workspace_digest": str(
                    data.get("end_digest") or data.get("workspace_digest") or ""
                ),
                "summary": "工作区未变，复用上次结果",
            })
        return reused
