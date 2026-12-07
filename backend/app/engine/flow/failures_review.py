"""评审面板的人工回退：按任务把 dev/verify/review 一起打回 pending 并唤醒运行。

从 `failures.py` 拆出（行为零变化）：这是唯一由外部（评审面板接口）直接调用的方法，
把它单独放一层，是为了让"人从报告里点回退"这条路径与自动回流互不干扰。
"""
from __future__ import annotations

from app.db.base import session_scope
from app.db.models import Run
from app.engine.gates import GateError

from .failures_tasks import _revert_tasks
from .runtime import emit


class FailureReviewMixin:
    """人工回退指定任务（评审面板的「回退选中任务」）。"""

    async def rework_review(self, run_id: str, task_uids: list[str],
                            feedback: str | None = None) -> dict:
        """人工从评审报告回退指定任务（评审面板的「回退选中任务」）。"""
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise GateError("运行不存在")
            if run.status not in ("waiting_human", "failed"):
                raise GateError("只有等待人工处理或失败的运行才能回退任务")
        _, nodes = self._load(run_id)
        dev_nodes = {
            n["node_key"][4:]: n for n in nodes if n["node_key"].startswith("dev_")
        }
        wanted = [str(uid).strip().upper() for uid in task_uids if str(uid).strip().upper() in dev_nodes]
        if not wanted:
            raise GateError("没有可回退的任务")
        review = next((n for n in nodes if n["type"] == "REVIEW"), None)
        verify = next((n for n in nodes if n["node_key"] == "verify"), None)
        message = (feedback or "").strip() or "人工依据评审意见回退，请修复后重新提交验证。"
        for uid in wanted:
            self._update_node(dev_nodes[uid]["id"], status="pending",
                              feedback=message, drop=["retry_at", "retry_count"])
        if verify is not None:
            self._update_node(verify["id"], status="pending", drop=["retry_at", "retry_count"])
        if review is not None:
            config = dict(review.get("config") or {})
            round_no = int(config.get("round") or 1)
            self._update_node(review["id"], status="pending", feedback=message,
                              extra={"round": round_no + 1}, drop=["retry_at"])
        _revert_tasks(run_id, wanted)
        self._set_run(run_id, status="running")
        await emit(run_id, "review_rework", review["id"] if review else None, {
            "targets": wanted, "feedback": message[:500],
        })
        self.kick(run_id)
        return {"run_id": run_id, "targets": wanted, "feedback": message}
