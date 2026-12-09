"""门相关的全部判定与挂起/恢复动作。"""

from __future__ import annotations

import asyncio
from datetime import datetime

from app.db.base import session_scope
from app.db.models import Gate, Node, Run
from app.engine import harness_adapter, judge
from app.engine.gate_ledger import GateConflictError
from app.engine.gates import GateError, gate_payload
from app.engine.gates import decide_gate as _decide_gate

from .base import _now
from .runtime import emit


def _normalize_reason(text: str | None) -> str:
    """失败原因归一：所有空白（含全角空格/换行/缩进）折成单个半角空格再比较。"""
    return " ".join(str(text or "").split())


def _decided_no_later_than(decided_at, since) -> bool:
    """门是否在人要求重跑的那一刻（含同一秒）之前就已经裁决。"""
    if since is None or decided_at is None:
        return False
    naive = decided_at.replace(tzinfo=None) if decided_at.tzinfo else decided_at
    return naive.replace(microsecond=0) <= since


class GateMixin:
    """门：开人工门、自动判、升级人工、裁决落地。"""

    async def _open_human_gate(self, run_id: str, node: dict) -> None:
        from app.engine.gates import request_gate

        hint = ""
        if dict(node.get("config") or {}).get("check"):
            try:
                hint = judge.hint_for_gate(run_id, node)
            except Exception:
                hint = ""
        self._update_node(node["id"], status="waiting_human",
                          extra={"hint": hint} if hint else None,
                          drop=None if hint else ["hint"])
        gate = request_gate(run_id, node["id"])
        self._set_run(run_id, status="waiting_human")
        await emit(run_id, "gate_requested", node["id"], gate)

    async def _auto_pass_gate(self, run_id: str, node: dict) -> None:
        """判定者是"自动"：不调模型、也不开门，直接完成并批准工件（详设 §5.3）。"""
        config = dict(node.get("config") or {})
        key = judge.checkpoint_key(config, node["node_key"])
        with session_scope() as s:
            gate = Gate(run_id=run_id, node_id=node["id"], status="approved", kind=key,
                        payload_json={"title": config.get("title") or node["name"]},
                        decision_json={"action": "approve", "option": "auto"},
                        decided_by="program", decided_at=_now())
            s.add(gate)
            s.flush()
            gate_id = gate.id
            row = s.get(Node, node["id"])
            if row is not None:
                row.status = "done"
            run = s.get(Run, run_id)
            if run is not None:
                run.status = "running"
                run.error = None
        artifact = config.get("artifact")
        if artifact:
            from app.artifacts.store import set_status

            set_status(run_id, artifact, "approved")
        decision = {"action": "approve", "option": "auto"}
        await emit(run_id, "checkpoint_decided", node["id"], {
            "gate_id": gate_id, "kind": key, "decided_by": "program", "decision": decision})
        await emit(run_id, "gate_decided", node["id"], {
            "gate_id": gate_id, "run_id": run_id, "status": "approved", "action": "approve",
            "feedback": None, "target_node": None, "reset_nodes": [],
            "decided_by": "program"})

    async def _judge_gate(self, run_id: str, node: dict) -> str:
        """判定者是"模型"：为这次判定建一条执行记录，调用裁决模型；判不了就留给人。"""
        attempt_no = self._next_attempt_no(node["id"])
        attempt_id = self._create_attempt(node["id"], attempt_no)
        self._update_node(node["id"], status="running", drop=["retry_at"])
        _, nodes = self._load(run_id)
        deps = [item for item in nodes if item["node_key"] in (node.get("deps") or [])]
        try:
            result = await judge.judge_gate(run_id, node, deps, attempt_id)
        except asyncio.CancelledError:
            self._fail_attempt(attempt_id, "模型判定被取消", reason_code="cancelled")
            raise
        except Exception as exc:                      # 判不了就留给人，不拖垮整场运行
            self._fail_attempt(attempt_id, f"模型判定失败：{exc}"[:2000], reason_code="model_error")
            return await self._gate_to_human(run_id, node, f"模型判定失败：{exc}")
        self._finish_attempt(attempt_id)
        await emit(run_id, "node_log", node["id"], {
            "level": "warn" if result["action"] == "open" else "info",
            "message": f"确认点判定：{result['action']}——{result.get('reason') or ''}"[:300]})
        if result["action"] == "open":
            with session_scope() as s:
                gate = (s.query(Gate)
                        .filter(Gate.node_id == node["id"], Gate.status == "open")
                        .order_by(Gate.id.desc()).first())
                body = gate_payload(s, gate) if gate is not None else None
            if body is not None:
                await emit(run_id, "gate_requested", node["id"], {
                    **body, "reason": result.get("reason") or "模型判定无效，转人工"})
                # 从 delegate 入口进来时门已存在（不走 request_gate），节点不会自己回到等人状态：
                # 判不了就明确置回 waiting_human，门开着等人工。
                # 门在判定期间已被处理（body 为 None）时不动节点与运行的状态——人的决定已经
                # 把它们放到了正确的位置，再置回等人会让调度循环停摆。
                self._update_node(node["id"], status="waiting_human")
                self._set_run(run_id, status="waiting_human")
        return result["action"]

    def _escalation_repeated(self, node_id: int, message: str) -> bool:
        """同一节点、同一条失败原因，人**在上一次要求重跑之后**已处理过（同意/驳回）。

        人工 approve 会写 ``last_human_retry_at``：该时刻（含同一秒）以前裁决的门全部
        作废，approve 自己不算「人已经处理过、还是不行」的证据。这样 approve 之后节点
        先拿到一整轮 max_attempts 预算，同因失败一次只够触发重试；预算再次耗尽才允许
        再转一次人工，而不是当场判死。
        """
        wanted = _normalize_reason(message)
        if not wanted:
            return False
        since = self._human_retry_since(node_id)
        with session_scope() as s:
            rows = (s.query(Gate)
                    .filter(Gate.node_id == node_id, Gate.status != "open",
                            Gate.feedback.isnot(None))
                    .order_by(Gate.id.desc()).limit(200).all())
            for row in rows:
                if _normalize_reason(row.feedback) != wanted:
                    continue
                if _decided_no_later_than(row.decided_at, since):
                    continue
                action = str((row.decision_json or {}).get("action") or "")
                if action in ("approve", "reject"):
                    return True
        return False

    def _human_retry_since(self, node_id: int):
        with session_scope() as s:
            row = s.query(Node).filter(Node.id == node_id).first()
            raw = str(((row.config_json if row else None) or {}).get("last_human_retry_at") or "")
        if not raw:
            return None
        try:
            stamp = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return stamp.replace(tzinfo=None) if stamp.tzinfo else stamp

    async def _gate_to_human(self, run_id: str, node: dict, reason: str) -> str:
        """判不了就留给人：已有决定的不动，否则保证有一扇开着的门，原因写进 hint。"""
        with session_scope() as s:
            latest = (s.query(Gate).filter(Gate.node_id == node["id"])
                      .order_by(Gate.id.desc()).first())
            action = str((latest.decision_json or {}).get("action") or "") if latest else ""
            is_open = latest is not None and latest.status == "open"
        if action in ("approve", "reject"):
            return action
        self._update_node(node["id"], status="waiting_human", extra={"hint": reason})
        if not is_open:
            from app.engine.gates import request_gate
            request_gate(run_id, node["id"])
        with session_scope() as s:
            gate = (s.query(Gate)
                    .filter(Gate.node_id == node["id"], Gate.status == "open")
                    .order_by(Gate.id.desc()).first())
            body = gate_payload(s, gate) if gate is not None else None
        if body is not None:
            await emit(run_id, "gate_requested", node["id"], {**body, "reason": reason})
        self._set_run(run_id, status="waiting_human")
        await emit(run_id, "node_log", node["id"], {
            "level": "error", "message": reason[:300]})
        return "open"

    def _gate_degraded(self, run_id: str) -> bool:
        with session_scope() as s:
            run = s.get(Run, run_id)
            control = dict(((run.config_json if run is not None else None) or {})
                           .get("control") or {})
            return bool(control.get("gate_degraded"))

    async def _compensate_dispatch_failure(self, gate_id: int, exc: Exception) -> None:
        """决策派发失败：自动开补偿门，同一门连续 2 次失败进入降级模式。

        门的语义是“有人在等”，派发挂了不该把人的决定一起挂掉；降级后允许仅落库审批
        （``decide_gate`` 跳过工件副作用），让人至少能把状态推下去。
        """
        feedback = f"decision_dispatch_failed: {type(exc).__name__}"
        degraded = False
        failures = 0
        with session_scope() as s:
            gate = s.get(Gate, gate_id)
            if gate is None:
                return
            run_id, node_id = gate.run_id, gate.node_id
            run = s.get(Run, run_id)
            if run is not None:
                config = dict(run.config_json or {})
                control = dict(config.get("control") or {})
                counters = dict(control.get("gate_dispatch_failures") or {})
                failures = int(counters.get(str(gate_id)) or 0) + 1
                counters[str(gate_id)] = failures
                control["gate_dispatch_failures"] = counters
                if failures >= 2:
                    control["gate_degraded"] = True
                    degraded = True
                config["control"] = control
                run.config_json = config
        from app.engine.gates import request_gate

        try:
            body = request_gate(run_id, node_id, feedback=feedback)
        except GateError:
            body = {"gate_id": gate_id, "run_id": run_id, "node_id": node_id}
        await emit(run_id, "gate_requested", node_id, {
            **body, "reason": feedback, "compensation": True,
        })
        if degraded:
            await emit(run_id, "gate_degraded", node_id, {
                "gate_id": gate_id, "reason": feedback, "failures": failures,
            })

    def _clear_dispatch_failures(self, gate_id: int) -> None:
        """成功派发后清掉该门的连续失败计数；降级标记保持粘滞，直到人工处理。"""
        with session_scope() as s:
            gate = s.get(Gate, gate_id)
            if gate is None:
                return
            run = s.get(Run, gate.run_id)
            if run is None:
                return
            config = dict(run.config_json or {})
            control = dict(config.get("control") or {})
            counters = dict(control.get("gate_dispatch_failures") or {})
            if counters.pop(str(gate_id), None) is None:
                return
            if counters:
                control["gate_dispatch_failures"] = counters
            else:
                control.pop("gate_dispatch_failures", None)
            config["control"] = control
            run.config_json = config

    async def decide_gate(self, *, gate_id: int, action: str, feedback: str | None = None,
                          target_node: str | None = None, decided_by: str = "human",
                          artifact_kind: str | None = None, artifact_body: str | None = None,
                          data: dict | None = None, idempotency_key: str | None = None,
                          escalated_to: str | None = None) -> dict:
        from app.engine import gate_actions, gate_ledger

        # 重放检查必须在写工件之前：否则刷新/重发会把同一个 edit_and_approve 写两版。
        # 未知动作交给引擎报 400，不在这里提前算哈希（否则可能先撞 stale）。
        preflight = (gate_ledger.preflight(gate_id, action, decided_by, idempotency_key)
                     if action in gate_actions.DECISION_ACTIONS
                     else {"target_hash": None, "replay": None})
        if preflight["replay"] is not None:
            return preflight["replay"]
        expected_hash = preflight["target_hash"]

        route = str((data or {}).get("route") or "").strip()
        route_spec = (self._route_spec(gate_id, route)
                      if action in ("approve", "edit_and_approve") and route else None)
        result: dict = {}
        edited: dict | None = None
        degraded = self._gate_degraded(self._run_of_gate(gate_id))
        artifact_skipped = bool(artifact_kind and artifact_body and degraded)
        if artifact_kind and artifact_body and not degraded:
            from app.artifacts.store import write_artifact

            edited = write_artifact(
                self._run_of_gate(gate_id), artifact_kind, artifact_body,
                created_by=decided_by, status="approved",
            )
        from app.db.models import Gate

        with session_scope() as s:
            gate_row = s.get(Gate, gate_id)
            gate_kind = gate_row.kind if gate_row is not None else None
            gate_meeting = gate_row.meeting_id if gate_row is not None else None
            gate_node = gate_row.node_id if gate_row is not None else None
        try:
            result = _decide_gate(
                gate_id=gate_id, action=action, feedback=feedback,
                target_node=target_node, decided_by=decided_by, data=data,
                idempotency_key=idempotency_key, expected_hash=expected_hash,
                escalated_to=escalated_to)
        except (GateError, GateConflictError):
            raise
        except Exception as exc:
            # 派发失败不等于人的决定失败：开补偿门，节点与 run 留在 waiting_human。
            await self._compensate_dispatch_failure(gate_id, exc)
            raise
        self._clear_dispatch_failures(gate_id)
        if result.get("replay"):
            return result
        if artifact_skipped:
            result["artifact_skipped"] = True
        if edited:
            result["edited_artifact"] = edited
        if route_spec is not None:
            result["skipped_nodes"] = await self._skip_route_nodes(
                result["run_id"], route_spec, route)
        await emit(result["run_id"], "gate_decided", None, result)
        if gate_meeting is not None:
            # 会议内确认点的人工决定：与委托、程序、模型四类判定者统一推 checkpoint_decided
            await emit(result["run_id"], "checkpoint_decided", gate_node, {
                "gate_id": gate_id, "kind": gate_kind, "decided_by": decided_by,
                "decision": {"action": action, **(data or {})}})
        if action == "reject" and result.get("reset_nodes"):
            await emit(result["run_id"], "nodes_reset", None,
                       {"nodes": result["reset_nodes"], "target": target_node})
        # 灰度为非 legacy 内核时，把门的决定回放给它（legacy 一次都不碰桥；桥出错只记 warning）。
        await harness_adapter.decide_gate(
            result["run_id"], gate_id=gate_id, action=action, feedback=feedback,
            target_node=target_node, edited_body=artifact_body,
            artifact_kind=artifact_kind or gate_kind,
        )
        self.kick(result["run_id"])
        return result

    def _route_spec(self, gate_id: int, route: str) -> dict:
        """通过时选择去向：必须在落决定之前校验，未知的去向让门保持开着。"""
        with session_scope() as s:
            gate = s.get(Gate, gate_id)
            if gate is None:
                raise GateError("门不存在")
            node = s.get(Node, gate.node_id)
            config = dict(node.config_json or {}) if node is not None else {}
        for item in config.get("routes") or []:
            if str(item.get("key") or "") == route:
                return dict(item)
        raise GateError("未知的去向")

    async def _skip_route_nodes(self, run_id: str, spec: dict, route: str) -> list[str]:
        """把去向里的节点逐个置为 skipped，各发一条带去向的 node_finished。"""
        skipped: list[tuple[int, str]] = []
        with session_scope() as s:
            rows = {row.node_key: row
                    for row in s.query(Node).filter(Node.run_id == run_id).all()}
            for key in [str(item) for item in spec.get("nodes") or []]:
                row = rows.get(key)
                if row is None or row.status in ("done", "skipped", "running"):
                    continue
                row.status = "skipped"
                skipped.append((row.id, key))
        for node_id, key in skipped:
            await emit(run_id, "node_finished", node_id, {
                "node_key": key, "skipped": True, "route": route})
        return [key for _, key in skipped]

    def _open_gate(self, run_id: str) -> bool:
        with session_scope() as s:
            return (
                s.query(Gate)
                .filter(Gate.run_id == run_id, Gate.status == "open")
                .first()
                is not None
            )

    def _run_of_gate(self, gate_id: int) -> str:
        with session_scope() as s:
            gate = s.get(Gate, gate_id)
            if gate is None:
                raise GateError("门不存在")
            return gate.run_id
