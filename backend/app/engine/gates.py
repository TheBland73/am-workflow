"""人工门决策：approve / reject（带反馈与目标节点）/ edit（编辑工件后通过）。

设计规格 §5.5：
- 门挂起时不占线程，只写状态与事件；
- 驳回必须带 feedback 与 target_node，目标节点 attempt+1，其后受影响节点重置 pending，
  反馈写入事件与目标工件，重新执行时由上下文组装注入。
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.artifacts.store import parse_front_matter
from app.config import settings
from app.db.base import session_scope
from app.db.models import Artifact, DecisionPoint, Gate, Meeting, Node
from app.engine import gate_actions, gate_ledger
from app.engine.feedback import with_feedback
from app.engine.node_actions import downstream_nodes
from app.engine.run_status import set_run_status
from app.llm.budget import truncate_to_tokens

# 要证据动作的固定回执模板：固定到"命令 + 退出码 + 摘要"，避免反馈退化成一句"再补补"。
EVIDENCE_REQUEST = "请补充证据：可复现的命令、退出码，以及结果摘要（receipt 六字段）。"

PENDING_TITLE = "待确认问题（需要你决定）"
_MEETING_LABELS = {"discussion": "讨论会议", "review": "评审会议", "confirm": "需求确认会议"}
_REPORT_KINDS = {"discussion": "discussion", "review": "review", "confirm": "review"}
_VERDICT_NAMES = {"accept": "接受", "conditional": "有条件接受", "return": "退回",
                  "pass": "通过", "fail": "不通过"}
_RANK = {"blocker": 0, "major": 1, "minor": 2}


class GateError(ValueError):
    pass


def _pending_questions(s, run_id: str) -> list[str]:
    """账本里待定的决策点，供方案确认门的卡片展示。

    必须复用调用方 session（连接池 size=1，另开 session 会在池上死等）。
    取最近一场讨论会议的账本；讨论会议还没开过时返回空列表。
    """
    meeting = (s.query(Meeting)
               .filter(Meeting.run_id == run_id, Meeting.protocol == "discussion")
               .order_by(Meeting.id.desc())
               .first())
    if meeting is None:
        return []
    rows = (s.query(DecisionPoint)
            .filter(DecisionPoint.meeting_id == meeting.id,
                    DecisionPoint.status == "deferred")
            .order_by(DecisionPoint.id.asc())
            .all())
    return [f"- [ ] {row.index} {row.title}：{row.conclusion or '各方理由见会议纪要'}"
            for row in rows]


def _artifact_body_in_session(s, run_id: str, kind: str, limit: int = 2000) -> str:
    """在同一会话里读工件正文（连接池 size=1，不能在这里再开 session）。"""
    row = (
        s.query(Artifact)
        .filter(Artifact.run_id == run_id, Artifact.kind == kind)
        .order_by(Artifact.version.desc())
        .first()
    )
    if row is None:
        return ""
    path = Path(row.path)
    if not path.is_absolute():
        path = settings.base_dir / path
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    _meta, body = parse_front_matter(text)
    return truncate_to_tokens(body.strip(), limit)


def _blocking_lines(meeting: Meeting) -> list[str]:
    state = dict(meeting.state_json or {})
    params = dict((meeting.config_json or {}).get("params") or {})
    if meeting.protocol == "review":
        line = str(params.get("min_blocking_severity") or "major")
        limit = _RANK.get(line, _RANK["major"])
        rows = [issue for issue in state.get("issues") or []
                if issue.get("standing", True)
                and _RANK.get(issue.get("severity"), _RANK["minor"]) <= limit]
    elif meeting.protocol == "confirm":
        rows = list(state.get("items") or [])
    else:
        rows = []
    lines = []
    for row in rows[:5]:
        location = row.get("location") or row.get("requirement") or row.get("index") or "—"
        lines.append(f"- {row.get('id', '')} [{location}] {row.get('problem') or ''}")
    return lines


def _upstream_lines(s, node: Node | None, run_id: str) -> list[str]:
    """上游会议的结论、轮次、前置检查，以及仍然成立的阻塞意见与报告要点。"""
    if node is None:
        return []
    by_key = {row.node_key: row for row in s.query(Node).filter(Node.run_id == run_id).all()}
    lines: list[str] = []
    for dep_key in node.deps_json or []:
        dep = by_key.get(dep_key)
        if dep is None or dep.type != "MEETING":
            continue
        meeting = (s.query(Meeting).filter(Meeting.node_id == dep.id)
                   .order_by(Meeting.id.desc()).first())
        if meeting is None:
            continue
        state = dict(meeting.state_json or {})
        label = _MEETING_LABELS.get(meeting.protocol, meeting.protocol)
        pieces = [f"{label}（第 {meeting.round or 1} 轮）"]
        verdict = str(state.get("verdict") or "")
        if verdict:
            pieces.append(f"结论：{_VERDICT_NAMES.get(verdict, verdict)}")
        if "precheck_ok" in state:
            pieces.append("前置检查通过" if state.get("precheck_ok")
                          else f"前置检查未通过：{state.get('precheck_reason') or ''}")
        lines.append("上游会议：" + "，".join(pieces) + "。")
        blocking = _blocking_lines(meeting)
        if blocking:
            lines.append("仍然成立且达到阻塞线的前五条意见：")
            lines.extend(blocking)
        report_kind = _REPORT_KINDS.get(meeting.protocol)
        if report_kind:
            excerpt = _artifact_body_in_session(s, run_id, report_kind)
            if excerpt:
                lines.append("报告要点：")
                lines.append(excerpt)
    return lines


def _previous_done_key(s, run_id: str, node: Node | None) -> str:
    """门前最近的一个已完成节点：驳回时「回到哪一段」的兜底目标。

    人工门自身不能当目标，所以跳过 HUMAN_GATE；按 (order_index, id) 取门前的最后一个。
    """
    if node is None:
        return ""
    rows = s.query(Node).filter(Node.run_id == run_id).all()
    earlier = [
        item for item in rows
        if item.id != node.id and item.type != "HUMAN_GATE"
        and item.status in ("done", "skipped")
        and (item.order_index, item.id) < (node.order_index, node.id)
    ]
    if not earlier:
        return ""
    return max(earlier, key=lambda item: (item.order_index, item.id)).node_key


def reject_target_of(s, gate: Gate, node: Node | None) -> str:
    """驳回要回到的节点键：门载荷 ``reject_target`` → 节点配置 ``reject_target`` → 门前一个完成节点。

    decide_gate 与 gate_payload 共用同一份推断，前端拿到的建议目标就是驳回时真正生效的目标。
    """
    if node is None:
        return ""
    for candidate in (dict(gate.payload_json or {}).get("reject_target"),
                      dict(node.config_json or {}).get("reject_target")):
        if candidate:
            return str(candidate)
    return _previous_done_key(s, gate.run_id, node)


def gate_payload(s, gate: Gate) -> dict:
    """门对外 payload：request_gate / get_gate / run 快照共用同一份字段。

    必须复用调用方 session（连接池 size=1，另开 session 会在池上死等）。
    会议内确认点（门上带类型）的标题与描述存在门的载荷里；工件确认点沿用节点配置，
    方案确认门的描述追加讨论里的未决议题。描述里已含该段落时不重复追加，保证幂等。
    """
    node = s.get(Node, gate.node_id)
    config = dict(node.config_json or {}) if node is not None else {}
    node_key = node.node_key if node is not None else ""
    payload = dict(gate.payload_json or {})
    description = str(payload.get("description") or "") if gate.kind else (config.get("description") or "")
    if node_key == "gate_proposal" and not gate.kind and PENDING_TITLE not in description:
        pending = _pending_questions(s, gate.run_id)
        if pending:
            description += f"\n\n{PENDING_TITLE}：\n" + "\n".join(pending)
    if config.get("check") and not gate.kind:
        upstream = _upstream_lines(s, node, gate.run_id)
        if upstream:
            description += "\n\n" + "\n".join(upstream)
    hint = str(config.get("hint") or "").strip()
    if hint:
        description = (description.rstrip() + "\n\n" + hint).strip()
    if not description and gate.feedback and not gate.kind:
        # 失败转人工的门没有配置说明：把失败原因写进描述，前端不至于只显示一个空「确认点」
        description = f"这一步没能完成，原因：\n{gate.feedback}"
    title = (payload.get("title") if gate.kind else None) or config.get("title")
    # 驳回时要回到哪一段：已判定的门给当时的目标，未判定的门给出建议目标（前端直接可用）。
    reject_target = (str(dict(gate.decision_json or {}).get("target_node") or "")
                     or str(payload.get("reject_target") or config.get("reject_target") or ""))
    if not reject_target and not gate.kind and gate.status == "open":
        reject_target = _previous_done_key(s, gate.run_id, node)
    requested = list(gate.requested_actions or [])
    if not requested:
        requested = gate_actions.requested_actions_for(gate_kind=gate.kind, node_config=config)
    return {
        "id": gate.id,
        "run_id": gate.run_id,
        "node_id": gate.node_id,
        "node_key": node_key,
        "meeting_id": gate.meeting_id,       # 会议内确认点所属的会议；人工门为空
        "status": gate.status,
        "feedback": gate.feedback,
        "decided_by": gate.decided_by,
        "created_at": gate.created_at.isoformat() if gate.created_at else None,
        "decided_at": gate.decided_at.isoformat() if gate.decided_at else None,
        "title": title or (node.name if node is not None else ""),
        "description": description,
        "artifact": config.get("artifact"),
        "kind": gate.kind or "",
        "payload": payload,
        "reject_target": reject_target,
        "decision": dict(gate.decision_json or {}),
        # S13：决策单锚点与前端动作白名单（旧门读作空值，按当前配置即时算）。
        "epoch": int(gate.epoch or 0),
        "target_hash": gate.target_hash,
        "requested_actions": requested,
    }


def request_gate(run_id: str, node_id: int, feedback: str | None = None, *,
                 kind: str | None = None, payload: dict | None = None,
                 requested_actions: list[str] | None = None) -> dict:
    """给节点开门；同一节点同时只保留一扇 open 门。

    已有 open 门就复用并把新原因写回，没有才新建；S18 的 `budget_extension` 门也走这里。
    """
    with session_scope() as s:
        node = s.get(Node, node_id)
        if node is None or node.run_id != run_id:
            raise GateError("节点不存在")
        gate = (s.query(Gate)
                .filter(Gate.run_id == run_id, Gate.node_id == node_id, Gate.status == "open")
                .order_by(Gate.id.desc()).first())
        if gate is None:
            gate = Gate(run_id=run_id, node_id=node_id, status="open", feedback=feedback,
                        kind=kind, payload_json=dict(payload or {}),
                        requested_actions=list(requested_actions or []))
            s.add(gate)
        else:
            if feedback and feedback != gate.feedback:
                gate.feedback = feedback
            if kind and not gate.kind:
                gate.kind = kind
            if payload:
                gate.payload_json = {**dict(gate.payload_json or {}), **payload}
            if requested_actions:
                gate.requested_actions = list(requested_actions)
        # 每次开门/复用都登记当前被审对象哈希：门打开之后工件再被改，判定时按 stale 拦下。
        gate_ledger.bind_gate(s, gate, node)
        node.status = "waiting_human"
        # 暂停位优先：条件 UPDATE，暂停期间开出来的门只挂节点，不把 run 拽回 waiting_human
        set_run_status(s, run_id, "waiting_human")
        s.flush()
        # 原返回字段（id/run_id/node_id/status/title/description/artifact）全部保留，
        # 其余字段为新增，向后兼容。
        return gate_payload(s, gate)


def get_gate(gate_id: int) -> dict | None:
    with session_scope() as s:
        gate = s.get(Gate, gate_id)
        if gate is None:
            return None
        return gate_payload(s, gate)


def open_gate_for_run(run_id: str) -> dict | None:
    with session_scope() as s:
        gate = (
            s.query(Gate)
            .filter(Gate.run_id == run_id, Gate.status == "open")
            .order_by(Gate.id.asc())
            .first()
        )
        return {"id": gate.id, "node_id": gate.node_id} if gate else None


def downstream_of(node_id: int, nodes: list[Node]) -> list[Node]:
    """返回依赖图上 node 的所有下游节点（含间接）。

    公共实现：节点血缘遍历统一收敛到 ``engine.node_actions.downstream_nodes``，
    ``decide_gate`` 的 reject 重置与节点动作的重置共用同一份算法，避免两份逻辑漂移。
    """
    node = next((item for item in nodes if item.id == node_id), None)
    if node is None:
        return []
    return downstream_nodes(nodes, node.node_key)


# 兼容旧私有名（orchestrator / 历史调用点仍可按 _downstream 引用）。
_downstream = downstream_of


def _reset(node: Node) -> None:
    node.status = "pending"


def _resolve_target(s, gate: Gate, gate_node: Node, target_node: str | None) -> Node:
    """驳回 / 回检查点共用的目标推断与校验。"""
    if not target_node:
        target_node = reject_target_of(s, gate, gate_node) or None
    if not target_node:
        raise GateError(
            "这次动作需要指定回到哪一段：门载荷与该门节点配置里都没有 reject_target，"
            "门前也没有已完成的节点，请带上 target_node")
    nodes = s.query(Node).filter(Node.run_id == gate.run_id).all()
    target = next((node for node in nodes if node.node_key == target_node), None)
    if target is None:
        raise GateError(f"目标节点不存在：{target_node}")
    if target.id == gate_node.id:
        raise GateError("目标节点不能是人工门自身")
    return target


def _reset_closure(s, gate_node: Node, target: Node, feedback: str) -> list[str]:
    """目标 + 下游回到 pending，反馈注入目标；返回被重置的 node_key 列表。"""
    nodes = s.query(Node).filter(Node.run_id == gate_node.run_id).all()
    target.status = "pending"
    target.config_json = with_feedback(target.config_json, feedback, "reject")
    reset_keys = [target.node_key]
    for downstream in downstream_of(target.id, nodes):
        if downstream.id == gate_node.id:
            continue
        if downstream.status in ("done", "failed", "waiting_human", "running", "ready"):
            _reset(downstream)
            reset_keys.append(downstream.node_key)
    return reset_keys


def _retry_baseline(gate_node: Node) -> int:
    """人工放行＝重新给一整轮重试预算；延迟 import 破 failures ↔ gates 的循环。"""
    from app.engine.orchestrator.failures import _attempts_used

    return _attempts_used(gate_node.id)


def _apply_meeting_checkpoint(gate: Gate, gate_node: Node, action: str,
                              feedback: str | None, data: dict | None) -> None:
    """会议内确认点：决定存在门上，节点回到待调度；驳回不需要目标节点。"""
    gate.status = "rejected" if action == "reject" else "approved"
    gate.decision_json = {"action": action, "feedback": feedback or "", "data": data or {}}
    gate_node.status = "pending"
    if action == "delegate":
        gate.decided_by = "user-delegated"


def _apply_approve(gate: Gate, gate_node: Node, action: str, feedback: str | None,
                   data: dict | None, now: datetime) -> str | None:
    """通过 / 编辑后通过：失败转人工的门重试节点，其余节点置 done 并批准工件。"""
    gate.status = "approved"
    gate.decision_json = {"action": action, "feedback": feedback or "", "data": data or {}}
    config = with_feedback(dict(gate_node.config_json or {}), None)
    approve_artifact: str | None = None
    if config.get("escalation"):
        # 失败转人工：人工确认后重试该节点，而不是把失败节点标记为完成
        gate_node.status = "pending"
        for key in ("escalation", "escalation_reason"):
            config.pop(key, None)
        config["retry_baseline"] = _retry_baseline(gate_node)
        config["last_human_retry_at"] = now.isoformat(timespec="seconds")
    else:
        gate_node.status = "done"
        approve_artifact = config.get("artifact")
    if feedback and feedback.strip():
        # 失败转人工时人手写的意见就是重试的输入，不能被上面的清空吞掉
        config = with_feedback(config, feedback, "user")
    gate_node.config_json = config
    return approve_artifact


def _workspace_rollback_sha(run_id: str, target: Node, data: dict | None) -> str | None:
    """git 开关下，目标节点检查点记录的工作区提交；off 或无检查点返回 None。"""
    if str(getattr(settings, "workspace_rollback", "off")).strip().lower() != "git":
        return None
    from app.engine.roles import support

    return support.checkpoint_git_head(
        run_id, target.node_key,
        checkpoint_id=str((data or {}).get("checkpoint_id") or ""),
    )


def _apply_reject(s, gate: Gate, gate_node: Node, target_node: str | None,
                  feedback: str, data: dict | None) -> tuple[str | None, list[str], str | None]:
    target = _resolve_target(s, gate, gate_node, target_node)
    gate.status = "rejected"
    gate.decision_json = {"action": "reject", "feedback": feedback,
                          "data": data or {}, "target_node": target.node_key}
    # 只有工作区真的能被回退时才 +1（02 §3.6）：否则代次变化会让旧决策无谓失效。
    rollback_sha = _workspace_rollback_sha(gate.run_id, target, data)
    if rollback_sha:
        epoch = gate_ledger.bump_run_epoch(s, gate.run_id)
        gate.epoch = epoch
        gate.decision_json["epoch"] = epoch
    gate_node.status = "pending"
    return target.node_key, _reset_closure(s, gate_node, target, feedback), rollback_sha


def _apply_request_evidence(gate: Gate, gate_node: Node, feedback: str | None,
                            data: dict | None) -> None:
    text = (feedback or "").strip() or EVIDENCE_REQUEST
    gate.status = "rejected"
    gate.decision_json = {"action": "request_evidence", "feedback": text, "data": data or {}}
    gate_node.status = "pending"
    gate_node.config_json = with_feedback(gate_node.config_json, text, "reject")


def _apply_rewind(s, gate: Gate, gate_node: Node, target_node: str | None,
                  feedback: str | None, data: dict | None
                  ) -> tuple[str | None, list[str], str | None]:
    target = _resolve_target(s, gate, gate_node, target_node)
    gate.status = "rejected"
    # rewind 显式回退：代次一定 +1（即使工作区开关 off，状态闭包也已回退）。
    gate.epoch = gate_ledger.bump_run_epoch(s, gate.run_id)
    rollback_sha = _workspace_rollback_sha(gate.run_id, target, data)
    gate.decision_json = {"action": "rewind_checkpoint", "feedback": feedback or "",
                          "data": data or {}, "target_node": target.node_key,
                          "epoch": gate.epoch}
    gate_node.status = "pending"
    reset_keys = _reset_closure(s, gate_node, target, feedback or "回到检查点重做")
    return target.node_key, reset_keys, rollback_sha


def _apply_retry_node(gate: Gate, gate_node: Node, feedback: str | None,
                      data: dict | None, now: datetime) -> None:
    gate.status = "approved"
    gate.decision_json = {"action": "retry_node", "feedback": feedback or "", "data": data or {}}
    gate_node.status = "pending"
    config = dict(gate_node.config_json or {})
    for key in ("escalation", "escalation_reason"):
        config.pop(key, None)
    config["retry_baseline"] = _retry_baseline(gate_node)
    config["last_human_retry_at"] = now.isoformat(timespec="seconds")
    gate_node.config_json = config


def _apply_simple_action(gate: Gate, gate_node: Node, action: str, feedback: str | None,
                         data: dict | None) -> str | None:
    """waive / accept_risk / delegate：落一个明确的节点状态，不重置下游。"""
    gate.status = "approved"
    gate.decision_json = {"action": action, "feedback": feedback or "", "data": data or {}}
    if action == "waive":
        gate.decision_json["waived"] = True
        gate_node.status = "skipped"
        return None
    if action == "accept_risk":
        gate.decision_json["risk"] = "accepted"
        gate_node.status = "done"
        return dict(gate_node.config_json or {}).get("artifact")
    gate_node.status = "pending"
    gate.decided_by = "user-delegated"
    return None


def decide_gate(*, gate_id: int, action: str, feedback: str | None = None,
                target_node: str | None = None, decided_by: str = "human",
                data: dict | None = None, idempotency_key: str | None = None,
                expected_hash: str | None = None,
                escalated_to: str | None = None) -> dict:
    """执行门决策（12 个动作，见 ``engine/gate_actions.py``）。

    幂等：同一 ``(gate_id, idempotency_key)`` 返回既有账本行并标 ``replay``，不再做
    状态迁移。陈旧：门打开后被审对象变了，``target_hash`` 对不上，抛 ``GateConflictError``。
    """
    spec = gate_actions.DECISION_ACTIONS.get(action)
    if spec is None:
        raise GateError(f"未知决策动作：{action}")
    with session_scope() as s:
        gate = s.get(Gate, gate_id)
        if gate is None:
            raise GateError("门不存在")
        gate_node = s.get(Node, gate.node_id)
        if gate_node is None:
            raise GateError("门节点不存在")

        prepared = gate_ledger.prepare(
            s, gate, action=action, actor=decided_by,
            supplied_key=idempotency_key, expected_hash=expected_hash)
        if prepared["replay"] is not None:
            return prepared["replay"]
        if gate.status != "open":
            raise GateError(f"门已处理（当前状态 {gate.status}）")

        meeting_checkpoint = gate_node.type == "MEETING" and bool(gate.kind)
        if meeting_checkpoint and action not in ("approve", "reject", "delegate"):
            raise GateError(f"会议内确认点不支持该动作：{action}")

        run_id = gate.run_id
        approve_artifact: str | None = None
        reset_keys: list[str] = []
        rollback_sha: str | None = None
        decided = action not in ("escalate", "noop_ack")
        now = datetime.now(UTC)
        if decided:
            if not str(decided_by or "").startswith("model:"):
                # 人做出任何决定：模型连续驳回的计数清零
                config = dict(gate_node.config_json or {})
                if "auto_rejects" in config:
                    config.pop("auto_rejects", None)
                    gate_node.config_json = config
            # 空反馈不覆盖原失败原因：_escalation_repeated 靠它识别「同一原因反复失败」。
            if feedback and feedback.strip():
                gate.feedback = feedback
            gate.decided_by = decided_by
            gate.decided_at = now

        if meeting_checkpoint:
            _apply_meeting_checkpoint(gate, gate_node, action, feedback, data)
        elif action in ("approve", "edit_and_approve"):
            approve_artifact = _apply_approve(gate, gate_node, action, feedback, data, now)
        elif action == "reject":
            if not feedback or not feedback.strip():
                raise GateError("驳回必须填写反馈")
            target_node, reset_keys, rollback_sha = _apply_reject(
                s, gate, gate_node, target_node, feedback, data)
        elif action == "request_evidence":
            _apply_request_evidence(gate, gate_node, feedback, data)
        elif action == "rewind_checkpoint":
            target_node, reset_keys, rollback_sha = _apply_rewind(
                s, gate, gate_node, target_node, feedback, data)
        elif action == "retry_node":
            _apply_retry_node(gate, gate_node, feedback, data, now)
        elif action in ("waive", "accept_risk", "delegate"):
            approve_artifact = _apply_simple_action(gate, gate_node, action, feedback, data)
        elif action == "abort":
            gate.status = "rejected"
            gate.decision_json = {"action": action, "feedback": feedback or "",
                                  "data": data or {}}
            set_run_status(s, run_id, "failed", error=feedback or "用户中止")

        if action not in ("escalate", "noop_ack", "abort"):
            # 暂停位优先：门裁决只放行节点，不把 run 从 paused 拽回 running
            set_run_status(s, run_id, "running")
        if decided and isinstance(data, dict) and "score" in data:
            # S13：判分结果与决定同一条记录，审计时不必再去翻事件。
            gate.decision_json = {**dict(gate.decision_json or {}), "score": data["score"]}

        result = {
            "gate_id": gate.id,
            "run_id": run_id,
            "status": gate.status,
            "action": action,
            "feedback": feedback,
            "target_node": target_node,
            "reset_nodes": reset_keys,
        }
        if meeting_checkpoint:
            result["checkpoint"] = True
        if action == "waive":
            result["waived"] = True
        elif action == "accept_risk":
            result["risk"] = "accepted"
        elif action == "escalate":
            result["escalated_to"] = escalated_to
        if target_node and action in ("rewind_checkpoint", "reject"):
            result["epoch"] = int(gate.epoch or 0)

        s.flush()
        gate_ledger.record(
            s, gate, action=action, actor=decided_by,
            target_hash_value=prepared["target_hash"] or "",
            key=prepared["idempotency_key"] or "",
            payload={"feedback": feedback or "", "target_node": target_node,
                     "data": data or {}, "escalated_to": escalated_to},
            result=result)
    if rollback_sha:
        # git 操作放事务外：回滚失败不回滚状态迁移（回不去也要能取证）。
        from app import storage

        result["workspace"] = storage.workspace_rewind(
            run_id, rollback_sha, epoch=int(result.get("epoch") or 0))
    if approve_artifact:
        # 人工门通过即视为该工件获批（单连接池：必须在事务外更新）
        from app.artifacts.store import set_status

        record = set_status(run_id, approve_artifact, "approved")
        if record:
            result["approved_artifact"] = {"kind": approve_artifact,
                                           "version": record["version"]}
    return result


def gate_to_dict(gate: Gate) -> dict:
    return {
        "id": gate.id, "run_id": gate.run_id, "node_id": gate.node_id,
        "status": gate.status, "feedback": gate.feedback,
        "decided_by": gate.decided_by,
        "decided_at": gate.decided_at.isoformat() if gate.decided_at else None,
    }
