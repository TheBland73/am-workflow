"""门相关的全部判定与挂起/恢复动作。"""

from __future__ import annotations

import asyncio
from datetime import datetime

from app.db.base import session_scope
from app.db.models import Gate, Node, Run
from app.engine import changelog, harness_adapter, judge, routes
from app.engine.gates import GateError, gate_payload
from app.engine.gates import decide_gate as _decide_gate

from .base import _now
from .runtime import emit


def _normalize_reason(text: str | None) -> str:
    """失败原因归一：所有空白（含全角空格）折成单个半角空格再比较。

    同一条原因会以不同面貌落库：模板拼接的 ``补齐这些章节## 目标与成功标准`` 没有分隔符，
    模型输出的换行/缩进/全角空格也各不相同。逐字比既会把同因漏判（于是又开一扇同款门），
    也会把不同因误判成同因（于是判死）。
    """
    return " ".join(str(text or "").split())


#: 「同因」扫描最多看多少扇带反馈的已决门。窗口只压带反馈的门：会议节点每个确认点都会
#: 建门、feedback 为空，若先按"最近 5 扇"一刀切，真正的同因门会被它们挤出窗口，熔断于是
#: 静默失效（review 节点本身就出现过 6 扇门）。
_REPEAT_SCAN_LIMIT = 200


def _decided_no_later_than(decided_at, since) -> bool:
    """门是否在人要求重跑的那一刻（含同一秒）之前就已经裁决。

    ``last_human_retry_at`` 是秒级字符串，``Gate.decided_at`` 带微秒：不截断的话同一次
    approve 会"看起来"晚于它自己写下的时间戳，于是被当成人已处理过的证据——那正是
    df1209a8dff3 里"点通过等于没点"的熔断路径。
    """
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
        """同一节点、同一条失败原因，人**在上一次要求重跑之后**已经把门处理过（同意/驳回）。

        判死语义（与 ``failures._handle_failure`` 的顺序保持一致）：

        - 重试预算还有 → 先带反馈重试，根本走不到这里；
        - 预算用完 → 同因再次出现：如果人**在重跑之前**已经处理过同因门（同意或驳回），
          说明再开一扇同款门也推进不了，判死，让人先去改配置/补组员；
        - 人**上一次处理就是点「通过」**（node.config 记了 ``last_human_retry_at``）等于
          "重新给一次机会"：该时刻（含同一秒）以前裁决的门全部作废，本次 approve 自己
          也不算数（``decided_at`` 与时间戳同为秒级比较）。所以完整语义是：
          人工 approve 之后，节点先拿到一整轮 ``max_attempts`` 的重试预算，同因失败一次
          只够触发重试；预算再次耗尽后允许把这一步**再转一次人工**，而不是当场判死。
          只有当人在预算耗尽后既不重跑也不放行（或旧数据里根本没有重试时间戳）时，
          那扇已经处理过的同因门才会终止运行。

        "同因"按空白归一后比较（见 :func:`_normalize_reason`）：换行、缩进、全角空格
        不该把同一条原因当成两条。
        """
        wanted = _normalize_reason(message)
        if not wanted:
            return False
        since = self._human_retry_since(node_id)
        with session_scope() as s:
            rows = (s.query(Gate)
                    .filter(Gate.node_id == node_id, Gate.status != "open",
                            Gate.feedback.isnot(None))
                    .order_by(Gate.id.desc()).limit(_REPEAT_SCAN_LIMIT).all())
            for row in rows:
                if _normalize_reason(row.feedback) != wanted:
                    continue
                # 人已经要求重跑：那一刻以前（含同一次升级门的 approve）的处理记录作废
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
        # 存的是「UTC、秒级、带 +00:00」的字符串：统一去掉时区后与 decided_at 比较，
        # 免得 naive/aware 相减报错（时间戳与门裁决的秒级对齐见 _decided_no_later_than）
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

            # 判定失败转人工：门带上类型与载荷，前端按升级卡展示原因与目标。
            request_gate(
                run_id, node["id"], feedback=reason, kind="escalation",
                payload={
                    "title": f"{node['name']}：需要你决定",
                    "description": reason,
                    "feedback": reason,
                    "targets": [node["node_key"]],
                },
            )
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

    async def decide_gate(self, *, gate_id: int, action: str, feedback: str | None = None,
                          target_node: str | None = None, decided_by: str = "human",
                          artifact_kind: str | None = None, artifact_body: str | None = None,
                          data: dict | None = None) -> dict:
        route = str((data or {}).get("route") or "").strip()
        route_spec = self._route_spec(gate_id, route) if action == "approve" and route else None
        result: dict = {}
        edited: dict | None = None
        if artifact_kind and artifact_body:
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
        result = _decide_gate(gate_id=gate_id, action=action, feedback=feedback,
                              target_node=target_node, decided_by=decided_by, data=data)
        if edited:
            result["edited_artifact"] = edited
        if route_spec is not None:
            result["skipped_nodes"] = await self._skip_route_nodes(
                result["run_id"], route_spec, route)
        # 人工/模型的裁断也要过图上的条件边：门批了哪条路由边决定，不由代码决定。
        if gate_node is not None:
            with session_scope() as s:
                row = s.get(Node, gate_node)
                node_key = row.node_key if row is not None else ""
            if node_key:
                routes.apply(result["run_id"], node_key, {"verdict": action})
        await emit(result["run_id"], "gate_decided", None, result)
        if gate_meeting is not None:
            # 会议内确认点的人工决定：与委托、程序、模型四类判定者统一推 checkpoint_decided
            await emit(result["run_id"], "checkpoint_decided", gate_node, {
                "gate_id": gate_id, "kind": gate_kind, "decided_by": decided_by,
                "decision": {"action": action, **(data or {})}})
        if action == "reject" and result.get("reset_nodes"):
            await emit(result["run_id"], "nodes_reset", None,
                       {"nodes": result["reset_nodes"], "target": target_node})
        # 门的决定是工作流里最需要留痕的一步：谁批的、驳了谁、驳完把哪几个节点打回。
        changelog.note(
            run_id=result["run_id"],
            kind="gate",
            action="approved" if action == "approve" else "rejected",
            title=f"确认点 #{gate_id} 被{decided_by}判「{action}」",
            ref=target_node or (f"gate:{gate_id}"),
            detail=(
                f"类型 {gate_kind or '—'}；"
                + (f"驳回后重置 {len(result['reset_nodes'])} 个节点；" if result.get("reset_nodes") else "")
                + ((feedback or "").strip()[:400] or "无附言")
            ),
            actor=decided_by,
        )
        # 门的决定回放给内核。P0-1 起门归后端（GATE_IN_KERNEL=False）恒返回 False，留给 P1-2 当开关位。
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

