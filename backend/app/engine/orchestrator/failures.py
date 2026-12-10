"""失败与回流：节点失败、评审驳回、角色升级、回看返工。"""

from __future__ import annotations

from datetime import timedelta

from app.config import settings
from app.db.base import session_scope
from app.db.models import Meeting, Node, NodeAttempt, Run, Task
from app.engine.doc_read import read_task_doc, task_rows
from app.engine.gates import GateError
from app.engine.runners import NodeContext, lesson_for

from .base import _now
from .runtime import emit

# 进程重启 / 运行取消留下的收据不是真实执行：没有回执、也没烧 token，不该占重试预算。
_VOID_ERROR_PREFIXES = ("进程重启", "运行被取消")


def _attempts_used(node_id: int, baseline: int = 0) -> int:
    """这个节点真正执行过的尝试次数（failed/done，排除重启/取消留下的空转收据）。

    ``baseline`` 是人工放行时记下的起点：那之前的尝试已由人处理过，不该继续占预算。
    """
    with session_scope() as s:
        rows = (
            s.query(NodeAttempt)
            .filter(NodeAttempt.node_id == node_id,
                    NodeAttempt.status.in_(("failed", "done")))
            .all()
        )
    used = 0
    for row in rows:
        if str(row.error or "").startswith(_VOID_ERROR_PREFIXES):
            continue
        used += 1
    return max(0, used - max(0, baseline))


def _doc_first_status(run_id: str) -> dict[str, str]:
    """文档优先的任务状态表：文档写了 ``status`` 就是它，没写才回落库（legacy run 即库值）。"""
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
    return {str(row["task_uid"]): str(row["status"]) for row in task_rows(run_id, rows)}


def _revert_tasks(run_id: str, task_uids: list[str], status: str = "pending") -> list[str]:
    """把任务打回去：库与文档都改，返回真正动过的 uid。

    要不要动手由文档说了算（``_doc_first_status``）：只比 ``Task.status`` 时，「文档说 done、
    库说 pending」会被当成「已经回退过」而漏改，评审报告接着按 done 读。
    写序先库后文档（同 ``runners.task_io._mark_task``）：回退动作不能被文档写失败挡住，
    文档写回是尽力而为的投影，失败只 warning。
    """
    current = _doc_first_status(run_id)
    changed = [uid for uid in task_uids if current.get(uid) not in (None, status)]
    if not changed:
        return []
    with session_scope() as s:
        for uid in changed:
            row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == uid).one_or_none()
            if row is not None:
                row.status = status
    from app.engine.runners.task_io import _write_status_back

    for uid in changed:
        _write_status_back(run_id, uid, status)
    return changed


def _node_keys(run_id: str) -> dict[str, str]:
    """任务 uid → 承载它的节点 key：文档写了 ``node-key`` 就用文档的，没写才回落库。

    空串一律保留（调用方靠它判断"这行没指定节点"），不做默认值归一。
    """
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
        keys = {str(row.task_uid): str(row.node_key or "") for row in rows}
    for task in read_task_doc(run_id).tasks:
        node_key = str(task.get("node_key") or "").strip()
        if node_key:
            keys[str(task.get("task_uid") or "")] = node_key
    return keys


def _max_attempts(node: dict) -> int:
    """节点重试预算：AM_RETRY_MATRIX=on 时按类型取矩阵值，否则沿用节点自带值。"""
    return settings.max_attempts_for(node["type"], int(node["max_attempts"]))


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


class FailureMixin:
    """失败回流：驳回级联、返工、角色升级、回看。"""

    async def _handle_failure(self, run_id: str, node: dict, attempt_id: int,
                              attempt_no: int, message: str, fatal: bool,
                              reason_code: str | None = None) -> None:
        if self._attempt_taken(attempt_id):
            # 收据已被作废：重试计数、退避、升级门都不该再按这次执行算一遍。
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": (f"{node['node_key']} 第 {attempt_no} 次执行的收据已被作废，"
                            f"失败不再入账（执行权已易主）：{message[:200]}"),
            })
            return
        self._fail_attempt(attempt_id, message, reason_code=reason_code)
        if reason_code == "budget":
            # 预算耗尽重跑同一个节点只会再烧一遍：拿钱换不来结论，必须由人把预算调大。
            # 不在这里开升级门——批准再跑一次是能点到的死循环。
            reason = (f"运行 token 预算已耗尽，{node['node_key']} 无法继续：{message[:300]}"
                      f"（把运行预算调大后重启这条运行，或换更省的模型再重跑）")
            self._update_node(node["id"], status="failed", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": message,
                                     "budget_exhausted": True})
            self._set_run(run_id, status="failed")
            await emit(run_id, "node_failed", node["id"], {
                "node_key": node["node_key"], "attempt": attempt_no, "error": message,
                "will_retry": False, "fatal": True, "reason_code": "budget",
            })
            await emit(run_id, "node_log", node["id"], {
                "level": "error", "message": reason[:300]})
            await emit(run_id, "run_error", None, {"error": reason[:500]})
            return
        # 预算按「真实执行过的尝试」算，而不是 attempt_no：热重启/人工放行后
        # attempt_no 会被历史收据推高，拿它比 max_attempts 会把刚重开的节点立刻又转人工。
        baseline = int((node["config"] or {}).get("retry_baseline") or 0)
        used = _attempts_used(node["id"], baseline)
        attempts_allowed = _max_attempts(node)
        retry = (not fatal) and used < attempts_allowed
        await emit(run_id, "node_failed", node["id"], {
            "node_key": node["node_key"], "attempt": attempt_no, "error": message,
            "will_retry": retry,
        })
        if retry:
            delay = self._retry_delay(attempt_no)
            seq = int((node["config"] or {}).get("feedback_seq") or 0)
            extra: dict = {"retry_count": attempt_no, "feedback_kind": "auto_retry",
                           "feedback_seq": seq + 1}
            if delay > 0:
                extra["retry_at"] = (_now() + timedelta(seconds=delay)).isoformat()
            self._update_node(node["id"], status="pending", feedback=message, extra=extra)
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": (
                    f"第 {attempt_no}/{attempts_allowed} 次尝试失败，"
                    f"{delay:.1f}s 后带反馈重试：{message[:300]}"
                ),
            })
            if delay > 0:
                await emit(run_id, "node_retry_scheduled", node["id"], {
                    "node_key": node["node_key"], "attempt": attempt_no,
                    "delay_s": round(delay, 3), "next_attempt": attempt_no + 1,
                })
            return

        from app.engine.gates import request_gate

        if self._escalation_repeated(node["id"], message):
            # 同一节点、同一条原因，人已经点过「同意」了，还凑不齐就只能认账：
            # 再开一扇一模一样的门，用户只会觉得「点同意没用」。
            reason = (f"同一原因已由人工处理过，仍然无法推进：{message[:400]}"
                      f"（要让这一步继续，先改配置或补组员，再点重试）")
            self._update_node(node["id"], status="failed", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": message,
                                     "escalation_repeated": True})
            self._set_run(run_id, status="failed")
            await emit(run_id, "node_log", node["id"], {
                "level": "error", "message": reason[:300]})
            await emit(run_id, "run_error", None, {"error": reason[:500]})
            return

        self._update_node(node["id"], status="waiting_human", feedback=message,
                          drop=["retry_at", "feedback_kind"],
                          extra={"escalation": True, "escalation_reason": message})
        gate = request_gate(run_id, node["id"], feedback=message)
        self._set_run(run_id, status="waiting_human")
        lesson_for(NodeContext(
            run_id=run_id, node_id=node["id"], node_key=node["node_key"], type=node["type"],
            name=node["name"], phase=node["phase"], config=node["config"] or {},
            assignee=node["assignee"] or {}, attempt_id=attempt_id, attempt_no=attempt_no,
        ), message)
        await emit(run_id, "gate_requested", node["id"], {
            **gate, "reason": "达到最大重试次数，转人工", "escalation": True,
        })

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

            gate = request_gate(run_id, node["id"], feedback=reason)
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
        duplicate = False
        with session_scope() as s:
            rows = (
                s.query(Node)
                .filter(Node.run_id == run_id)
                .order_by(Node.order_index.asc(), Node.id.asc())
                .all()
            )
            reopen = [r for r in rows if r.node_key in targets and r.status != "running"]
            # 同一份反馈被重复回流（并行执行器、重入的协议）：目标已经在别人手里重开，
            # 这次不能再算一轮——否则轮次被空耗、发起节点被打回 pending 却永远等不到就绪。
            duplicate = bool(targets) and not reopen
            initiator = s.get(Node, node["id"])
            if duplicate:
                if initiator is not None and initiator.status == "running":
                    initiator.status = "pending"
            elif initiator is not None:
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
            if not duplicate:
                for other in reopen:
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
        if duplicate:
            await emit(run_id, "node_rerouted", node["id"], {
                "from": node["node_key"], "targets": [], "round": round_no,
                "max_rounds": max_rounds, "escalated": False, "duplicate": True})
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": (f"回流目标未重置（正在运行或不存在）：{'、'.join(targets)}；"
                            f"同一份回流已经生效，本次不重复计入轮次（round={round_no}）"),
            })
            return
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

            gate = request_gate(run_id, node["id"], feedback=reject)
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

    def _nodes_for_targets(self, run_id: str, targets: list[str],
                           nodes: list[dict]) -> list[str]:
        """任务 uid → 承载它的节点 key。

        角色层只认任务（"T3 不合格"），编排器只认节点（"dev_T3 要重跑"），这里做桥接。
        顺序：任务行的 node_key（文档优先） → 旧模板的 dev_<uid> → 同名节点。
        """
        by_key = {n["node_key"]: n for n in nodes}
        wanted: list[str] = []
        keys = _node_keys(run_id)
        for uid in targets:
            key = str(uid or "").strip()
            if not key:
                continue
            candidates = []
            if keys.get(key, "").strip():
                candidates.append(keys[key])
            candidates.extend([f"dev_{key}", key])
            for candidate in candidates:
                if candidate in by_key and candidate not in wanted:
                    wanted.append(candidate)
                    break
        return wanted

    async def _escalate_role(self, run_id: str, node: dict, attempt_id: int,
                             attempt_no: int, reason: str, result: dict,
                             event: str) -> None:
        from app.engine.gates import request_gate

        # 供应商掉线、配置写错这类问题，人点一百次同意也没用：同一原因已经处理过一次，
        # 说明再开一扇同款门只会把页面变成「点同意 → 又报错」的死循环，直接停下来。
        if self._escalation_repeated(node["id"], reason):
            message = (f"同一原因已经处理过一次，仍然失败：{reason[:300]}"
                       f"（先修好供应商或配置，再在这一步点重试）")
            self._update_node(node["id"], status="failed", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": reason,
                                     "escalation_repeated": True})
            self._set_run(run_id, status="failed")
            await emit(run_id, "node_log", node["id"], {
                "level": "error", "message": message[:300]})
            await emit(run_id, "run_error", None, {"error": message[:500]})
            return

        self._update_node(node["id"], status="waiting_human", feedback=reason,
                          drop=["retry_at"],
                          extra={"escalation": True, "escalation_reason": reason})
        gate = request_gate(run_id, node["id"], feedback=reason)
        self._set_run(run_id, status="waiting_human")
        lesson_for(NodeContext(
            run_id=run_id, node_id=node["id"], node_key=node["node_key"], type=node["type"],
            name=node["name"], phase=node["phase"], config=dict(node["config"] or {}),
            assignee=node.get("assignee") or {}, attempt_id=attempt_id, attempt_no=attempt_no,
        ), reason)
        await emit(run_id, event, node["id"], {
            "round": result.get("round"), "targets": result.get("targets") or [],
            "summary": str(result.get("summary") or "")[:500], "escalated": True,
        })
        await emit(run_id, "gate_requested", node["id"], {
            **gate, "reason": reason, "escalation": True,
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

    async def _handle_restore_result(self, run_id: str, node: dict,
                                     attempt_no: int, result: dict) -> None:
        """回滚节点返回 restore_to：把目标及其下游作废回 pending，回滚节点自身不再重跑。

        三种出口，节点状态由这里自己负责（调用方不再补 done）：
        - 目标不存在：只告警，节点算完成（回滚请求无效不该让整条图反复重跑）；
        - 超过 max_restores：保留 last good 不再回滚，节点与 run 都 failed；
        - 正常：作废目标与下游，节点 done 并记 restore_count。
        """
        from app.engine.roles import support as role_support

        config = dict(node.get("config") or {})
        used = int(config.get("restore_count") or 0) + 1
        max_restores = max(1, int(config.get("max_restores") or 2))
        key = str(result.get("restore_to") or "").strip()
        _, nodes = self._load(run_id)
        by_key = {n["node_key"]: n for n in nodes}
        if key not in by_key:
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": f"回滚目标 {key or '（未指定）'} 不在本次运行里，未作废任何节点",
            })
            self._update_node(node["id"], status="done", clear_feedback=True,
                              drop=["retry_at", "retry_count"])
            return
        if used > max_restores:
            reason = (f"回滚次数已达上限 {max_restores} 次，停止回滚并保留最后可用状态"
                      f"（需人工判断是否放弃或改建计划）")
            self._update_node(node["id"], status="failed", feedback=reason,
                              drop=["retry_at", "retry_count"],
                              extra={"escalation": True, "escalation_reason": reason})
            self._set_run(run_id, status="failed")
            await emit(run_id, "node_log", node["id"], {
                "level": "error", "message": reason[:300]})
            await emit(run_id, "run_error", None, {"error": reason[:500]})
            return

        victims = role_support.invalidate_downstream(run_id, key, include_self=True)
        # 回滚节点自身会被一起作废（按 order_index），随后立刻改回 done；
        # 对外只报真正的"被作废对象"，否则界面上会看到回滚节点自己回滚自己。
        reported = [v for v in victims if v != node["node_key"]]
        await emit(run_id, "nodes_restored", node["id"], {
            "restore_to": key, "attempt": attempt_no, "restore_count": used,
            "invalidated": reported,
            "targets": list(result.get("targets") or []),
            "summary": str(result.get("summary") or "")[:500],
        })
        # 回滚节点自身保持完成：否则它会把自己刚作废的下游再回滚一遍。
        self._update_node(node["id"], status="done", clear_feedback=True,
                          extra={"restore_count": used}, drop=["retry_at", "retry_count"])
        await emit(run_id, "node_log", node["id"], {
            "level": "warn",
            "message": f"第 {used}/{max_restores} 次回滚：{key} 及其下游已重置（{len(reported)} 个节点）",
        })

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
