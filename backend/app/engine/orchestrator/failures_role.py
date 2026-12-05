"""角色判定与回滚节点的人工出口：升级到门、按目标作废下游。

从 `failures.py` 拆出（行为零变化）：这一组方法只处理"角色说不行"与"回滚请求"两种
结果，共同点是不碰轮次计数（轮次判定留在 `failures.py` 的三个 ``_handle_*`` 里）。
"""
from __future__ import annotations

from app.engine.runners import NodeContext, lesson_for

from .failures_flow import _escalation_payload
from .runtime import emit


class FailureRoleMixin:
    """角色升级与回滚：同一原因重复失败直接停，否则开门等人。"""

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

        if await self._circuit_open(run_id, node, reason, attempt_no):
            return
        self._update_node(node["id"], status="waiting_human", feedback=reason,
                          drop=["retry_at"],
                          extra={"escalation": True, "escalation_reason": reason})
        gate = request_gate(run_id, node["id"], feedback=reason, kind="escalation",
                            payload=_escalation_payload(node, reason,
                                                        round=result.get("round")))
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

    async def _handle_restore_result(self, run_id: str, node: dict,
                                     attempt_no: int, result: dict) -> None:
        """回滚节点返回 restore_to：把目标及其下游作废回 pending，回滚节点自身不再重跑。

        三种出口，节点状态由这里自己负责（调用方不再补 done）：
        - 目标不存在：只告警，节点算完成（回滚请求无效不该让整条图反复重跑）；
        - 超过 max_restores：升级人工，节点 waiting_human；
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
            reason = f"回滚次数已达上限 {max_restores} 次，需人工判断是否放弃或改建计划"
            await self._escalate_role(run_id, node, 0, attempt_no, reason,
                                      {**result, "round": used}, "nodes_restored")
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
