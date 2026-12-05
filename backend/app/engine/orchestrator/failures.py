"""失败与回流：节点失败、评审驳回、角色升级、回看返工。

实现按「失败主分流 / 任务桥接 / 角色升级与回滚 / 评审人工回退」拆到同目录的
`failures_flow.py`、`failures_tasks.py`、`failures_role.py`、`failures_review.py`；
本文件保留轮次判定与三个 ``_handle_*`` 回流入口，并作为唯一出口：
调用方 ``from app.engine.orchestrator.failures import X`` 一行都不用改。
"""
from __future__ import annotations

# ruff: noqa: F401  本模块是 failures 的对外面：下面既有自用导入，也有为重导出保留的导入
import json
import shutil
from collections import Counter
from datetime import timedelta
from pathlib import Path

from app.config import settings
from app.db.base import session_scope
from app.db.models import Meeting, Message, Node, NodeAttempt, Run, Task
from app.engine import changelog
from app.engine.doc_read import read_task_doc, task_rows
from app.engine.gates import GateError
from app.engine.runners import NodeContext, lesson_for
from app.storage import run_dir, workspace_dir

from . import repair as repair_flow
from .base import _now
from .failures_flow import (
    _ESCALATION_LIMIT,
    _FREEZE_FILE_LIMIT,
    _FREEZE_SKIP_DIRS,
    _FREEZE_TOTAL,
    _VOID_ERROR_PREFIXES,
    _attempts_used,
    _behaviour_hint,
    _bump_escalation_streak,
    _escalation_payload,
    _freeze_name,
    _freeze_scene,
    _freeze_stem,
    _freeze_workspace,
    _with_hint,
)
from .failures_flow import FailureFlowMixin as _FlowMixin
from .failures_review import FailureReviewMixin as _ReviewMixin
from .failures_role import FailureRoleMixin as _RoleMixin
from .failures_tasks import FailureTaskMixin as _TaskMixin
from .failures_tasks import (
    _doc_first_status,
    _node_keys,
    _revert_tasks,
)
from .runtime import emit


def _round_ceiling(configured: int) -> int:
    """返工轮数的运维上限（`AM_MAX_REWORK_ROUNDS`）：节点 config 只能往下调。

    人显式放行的 `extra_round` 不受它约束——那是人的决定，不是配置的默认值。
    """
    return max(1, min(int(configured), int(settings.max_rework_rounds)))


def _with_feedback(config: dict | None, feedback: str | None,
                   kind: str | None = None) -> dict:
    """经包入口取 `with_feedback`：`tests/test_reroute_marker.py` 打桩的是
    `app.engine.orchestrator.with_feedback`，直接 import 会让补丁失效。"""
    from app.engine import orchestrator as pkg

    return pkg.with_feedback(config, feedback, kind)


class FailureMixin(_FlowMixin, _TaskMixin, _RoleMixin, _ReviewMixin):
    """失败回流：驳回级联、返工、角色升级、回看。"""

    async def _handle_reroute(self, run_id: str, node: dict, instruction: dict) -> None:
        """把指令里的节点定点重开并带反馈（不级联），当前节点轮次加一；轮次用尽转人工。

        评审、确认这类循环靠它承载：评审会议依赖讨论会议，所以讨论会议重跑完成之前，
        评审会议不会被调度。extra_round 为真表示人已同意再评一轮：轮次和上限一起加一。
        """
        config = dict(node["config"] or {})
        try:
            round_no = max(1, int(config.get("round") or 1))
            max_rounds = _round_ceiling(int(config.get("max_rounds") or 3))
        except (TypeError, ValueError):
            round_no, max_rounds = 1, _round_ceiling(3)
        targets = [str(key) for key in (instruction.get("targets") or [])]
        feedback = str(instruction.get("feedback") or "")
        extra_round = bool(instruction.get("extra_round"))

        if round_no >= max_rounds and not extra_round:
            reason = f"回流已达 {max_rounds} 轮：{feedback[:500]}"
            self._update_node(node["id"], status="waiting_human", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": reason})
            from app.engine.gates import request_gate

            if await self._circuit_open(run_id, node, reason, round_no):
                return
            gate = request_gate(run_id, node["id"], feedback=reason, kind="escalation",
                                payload=_escalation_payload(node, reason, targets=targets,
                                                            round=round_no))
            self._set_run(run_id, status="waiting_human")
            await emit(run_id, "node_rerouted", node["id"], {
                "from": node["node_key"], "targets": targets, "round": round_no,
                "max_rounds": max_rounds, "escalated": True})
            await emit(run_id, "gate_requested", node["id"],
                       {**gate, "reason": "回流轮次用尽，转人工", "escalation": True})
            return

        bump = {"round": round_no + 1}
        if extra_round:
            bump["max_rounds"] = max(max_rounds, round_no + 1)
        self_feedback = str(instruction.get("self_feedback") or "").strip()
        # 发起节点、目标节点与"已回流"标记放进同一个事务：进程级中断不会留下
        # "轮次已加、目标没重开"或"目标对同一反馈重复返工"的半截状态。
        reset: list[str] = []
        with session_scope() as s:
            initiator = s.get(Node, node["id"])
            if initiator is not None:
                cfg = dict(initiator.config_json or {})
                if self_feedback:
                    updated = _with_feedback(cfg, self_feedback, "reroute_self")
                    cfg = {**updated, **bump}
                    cfg.pop("retry_at", None)
                else:
                    cfg = {**cfg, **bump}
                    cfg.pop("retry_at", None)
                    cfg.pop("feedback", None)
                    cfg.pop("feedback_kind", None)
                initiator.config_json = cfg
                initiator.status = "pending"
            rows = (
                s.query(Node)
                .filter(Node.run_id == run_id)
                .order_by(Node.order_index.asc(), Node.id.asc())
                .all()
            )
            for other in rows:
                if other.node_key in targets and other.status != "running":
                    updated = _with_feedback(dict(other.config_json or {}), feedback, "reroute")
                    cfg = {**updated}
                    cfg.pop("retry_at", None)
                    cfg.pop("retry_count", None)
                    other.config_json = cfg
                    other.status = "pending"
                    reset.append(other.node_key)
            # "已回流"的标记在目标节点确实重开之后才写（目标正在运行被跳过时不写）：
            # 协议不再提前写，这样进程在编排器接受回流之前中断时，重入的协议会重新发起回流而不是空等返工。
            if reset:
                meeting = (
                    s.query(Meeting)
                    .filter(Meeting.node_id == node["id"])
                    .order_by(Meeting.id.desc())
                    .first()
                )
                if meeting is not None:
                    meeting.state_json = {**(meeting.state_json or {}), "rework_pending": True}
        await emit(run_id, "node_rerouted", node["id"], {
            "from": node["node_key"], "targets": reset, "round": round_no + 1,
            "max_rounds": bump.get("max_rounds", max_rounds), "escalated": False})
        skipped = [key for key in targets if key not in reset]
        if skipped:
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": f"回流目标未重置（正在运行或不存在）：{'、'.join(skipped)}"})

    async def _handle_review_block(self, run_id: str, node: dict, attempt_id: int,
                                   attempt_no: int, result: dict) -> None:
        """评审阻塞：回退对应 dev 任务并重跑 verify/review；轮次用尽则转人工门。"""
        config = dict(node.get("config") or {})
        round_no = int(config.get("round") or 1)
        max_rounds = _round_ceiling(int(config.get("max_rounds") or 2))
        summary = str(result.get("summary") or "评审未通过")
        _, nodes = self._load(run_id)
        dev_nodes = {
            n["node_key"][4:]: n for n in nodes if n["node_key"].startswith("dev_")
        }
        targets = [str(uid) for uid in (result.get("targets") or [])]
        targets = [uid for uid in targets if uid in dev_nodes]
        if not targets:
            targets = [uid for uid, n in dev_nodes.items() if n["status"] == "done"]
        message = summary
        if result.get("blocking"):
            message = f"{summary}（{result.get('blocking')} 个阻塞项）"

        if round_no >= max_rounds:
            reject = f"评审连续 {round_no} 轮未通过，返工轮次已用尽：{summary}"
            self._update_node(
                node["id"], status="waiting_human", feedback=reject, drop=["retry_at"],
                extra={"escalation": True, "escalation_reason": reject},
            )
            from app.engine.gates import request_gate

            if await self._circuit_open(run_id, node, reject, round_no):
                return
            gate = request_gate(run_id, node["id"], feedback=reject, kind="escalation",
                                payload=_escalation_payload(node, reject, targets=targets,
                                                            round=round_no))
            self._set_run(run_id, status="waiting_human")
            await emit(run_id, "review_blocked", node["id"], {
                "round": round_no, "max_rounds": max_rounds, "targets": targets,
                "summary": summary[:500], "escalated": True,
            })
            await emit(run_id, "gate_requested", node["id"], {
                **gate, "reason": "评审阻塞且返工轮次用尽", "escalation": True,
            })
            lesson_for(NodeContext(
                run_id=run_id, node_id=node["id"], node_key=node["node_key"],
                type=node["type"], name=node["name"], phase=node["phase"],
                config=config, assignee=node.get("assignee") or {},
                attempt_id=attempt_id, attempt_no=attempt_no,
            ), reject)
            return

        # 回退：dev 目标 + verify + review 自身（review 轮次 +1）。
        self._update_node(node["id"], status="pending", feedback=message,
                          extra={"round": round_no + 1}, drop=["retry_at"])
        for other in nodes:
            if other["node_key"] == "verify" and other["status"] in ("done", "failed", "running"):
                self._update_node(other["id"], status="pending", drop=["retry_at"])
        _revert_tasks(run_id, targets)
        for uid in targets:
            self._update_node(dev_nodes[uid]["id"], status="pending",
                              feedback=message, drop=["retry_at"])
        await emit(run_id, "review_blocked", node["id"], {
            "round": round_no, "max_rounds": max_rounds, "targets": targets,
            "issues": int(result.get("issues") or 0),
            "blocking": int(result.get("blocking") or 0),
            "summary": summary[:500], "escalated": False,
        })
        await emit(run_id, "node_log", node["id"], {
            "level": "warn",
            "message": (
                f"评审第 {round_no}/{max_rounds} 轮发现阻塞，已回退 "
                f"{', '.join(targets) or '（无目标）'} 并重跑验证"
            ),
        })

    async def _handle_role_rework(self, run_id: str, node: dict, attempt_id: int,
                                  attempt_no: int, result: dict) -> None:
        """角色判定 block/rework：按任务定位节点，重置目标与下游，判据节点轮次 +1。"""
        from app.engine.roles import support as role_support

        config = dict(node.get("config") or {})
        round_no = int(config.get("round") or 1)
        max_rounds = _round_ceiling(int(config.get("max_rounds") or 2))
        summary = str(result.get("summary") or "角色判定未通过")
        blocking = int(result.get("blocking") or 0)
        message = f"{summary}（{blocking} 个阻塞项）" if blocking else summary
        targets = [str(uid) for uid in (result.get("targets") or [])]

        _, nodes = self._load(run_id)
        target_keys = self._nodes_for_targets(run_id, targets, nodes)
        target_keys = [key for key in target_keys if key != node["node_key"]]

        if not target_keys:
            # 没有可定位的目标就不许"全量重跑"糊过去：那是掩盖定位失败。
            reason = f"{summary}（未给出可定位的返工目标，需人工指定）"
            await self._escalate_role(run_id, node, attempt_id, attempt_no, reason, result,
                                      "role_blocked")
            return

        if round_no >= max_rounds:
            reason = f"返工 {round_no} 轮仍未通过，轮次已用尽：{summary}"
            result = {**result, "round": round_no}
            await self._escalate_role(run_id, node, attempt_id, attempt_no, reason, result,
                                      "role_blocked")
            return

        for key in target_keys:
            role_support.invalidate_downstream(run_id, key, include_self=True)
            target = next((n for n in nodes if n["node_key"] == key), None)
            if target is not None:
                self._update_node(target["id"], status="pending", feedback=message,
                                  drop=["retry_at", "retry_count"])
        self._update_node(node["id"], status="pending", feedback=message,
                          extra={"round": round_no + 1}, drop=["retry_at"])
        await emit(run_id, "role_blocked", node["id"], {
            "role": str(result.get("role") or ""),
            "round": round_no, "max_rounds": max_rounds,
            "targets": target_keys, "blocking": blocking,
            "summary": summary[:500], "escalated": False,
        })
        await emit(run_id, "node_log", node["id"], {
            "level": "warn",
            "message": (
                f"第 {round_no}/{max_rounds} 轮未通过，已回退 "
                f"{', '.join(target_keys)} 并重跑下游"
            ),
        })
