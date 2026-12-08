"""名单与立场阶段的步骤：不调模型的组织工作在此。"""
from __future__ import annotations

from app.artifacts.store import (
    latest_artifact,
    write_artifact,
)
from app.engine.runners import NodeFailureError
from app.engine.validate import validate_artifact
from app.meeting import minutes, proposal, store
from app.meeting.calls import CallOutputError, speak, speak_many
from app.meeting.checkpoints import record_auto_decision
from app.meeting.protocols.base import advance, done, suspend
from app.meeting.rules import (
    DEFERRED,
    snapshot,
)
from app.meeting.speak_extra import speak_many_resilient

from .constants import (
    POSITION_INSTRUCTION,
    STANCE_INSTRUCTION,
)
from .state import (
    _apply_stances,
    _charter,
    _close,
    _feedback_segments,
    _ledger_updated,
    _log_ignored_new_points,
    _open_points,
    _points,
    _roster_description,
    _settle_round,
    _stance_view,
    _write_charter,
)
from .validators import _validate_position, _validate_stances


class RosterSteps:
    """名单、立场、初稿保存这几步的宿主。"""



    async def on_enter(self, mtg) -> None:
        state = mtg.state()
        mtg.consume_feedback()
        state = mtg.state()
        feedback = str(state.get("reopen_feedback") or "").strip()
        if not feedback:
            return
        # 只有已经推进到议题与表态阶段，反馈才走"复议"。澄清、名单阶段的反馈
        # 不能把会议直接跳到复议：否则名单、立场、议题都不会执行，会议空着就成稿。
        if not (state.get("roster_done") and _points(mtg)):
            if not state.get("early_feedback"):
                speaker = ("评审意见" if state.get("feedback_kind")
                           in ("reroute", "reroute_self") else "用户")
                phase = store.get_meeting(mtg.meeting_id)["phase"]
                # 断点保护：反馈发言已经落盘就不再重复写（按轮次与内容去重，复议分支的记法）
                existing = {turn["content"] for turn in store.round_turns(
                    mtg.meeting_id, round=mtg.meeting_round(), kinds=["user_feedback"])}
                if feedback not in existing:
                    store.add_turn(mtg.meeting_id, round=mtg.meeting_round(), phase=phase,
                                   speaker_id=None, speaker_name=speaker, kind="user_feedback",
                                   content=feedback)
                changes = {"early_feedback": feedback, "reopen_feedback": ""}
                if phase == "roster":
                    changes["roster_feedback"] = feedback
                mtg.set_state(**changes)
            return
        mtg.set_state(reopen_feedback=feedback)
        store.update_meeting(mtg.meeting_id, phase="reopen")


    async def step_roster(self, mtg):
        state = mtg.state()
        if state.get("roster_done"):
            return advance()
        params = mtg.params()
        minimum = max(1, int(params.get("participants_min") or 1))
        maximum = max(minimum, int(params.get("participants_max") or minimum))
        spec = (mtg.run_config().get("rosters") or {}).get("participants") or {}
        fixed = int(spec["count"]) if spec.get("count") else None
        low, high = (minimum, maximum) if fixed is None else (fixed, fixed)
        if not state.get("roster"):
            await self._propose(mtg, spec, low, high)
        source = mtg.state()["roster_source"]
        decider = mtg.decider("roster")
        if source == "user" or decider == "auto":
            if source != "user":
                await record_auto_decision(
                    mtg, "roster", decided_by="program", title="参会名单自动生效",
                    decision={"action": "approve",
                              "participants": [row["display_name"]
                                               for row in mtg.participants("participant")]})
            return self._finish_roster(mtg)
        decision = mtg.decision()
        if decision is None:
            return suspend(await mtg.open_checkpoint(
                "roster", title="请确认参会名单",
                description=_roster_description(mtg.state()["roster"], low, high, fixed),
                payload={"proposed": mtg.state()["roster"], "min": low, "max": high,
                         "fixed": fixed}))
        if decision["action"] == "approve" and mtg.participants("participant"):
            return self._finish_roster(mtg, ack_gate_id=decision["gate_id"])
        # 驳回，或者通过时名单是空的：带着意见重新提议；撤名单与决定认领一次写完
        for row in mtg.participants("participant"):
            store.update_participant(row["id"], status="removed")
        mtg.set_state(roster=None, handled_gate_id=decision["gate_id"],
                      roster_feedback=decision.get("feedback") or "至少需要一名参会角色")
        return advance("roster")


    def _finish_roster(self, mtg, ack_gate_id: int | None = None):
        _write_charter(mtg)
        changes = {"roster_done": True}
        if ack_gate_id is not None:
            changes["handled_gate_id"] = ack_gate_id   # 名单生效与决定认领一次写完
        mtg.set_state(**changes)
        return advance()


    async def step_positions(self, mtg):
        members = mtg.participants("participant")
        if not members:
            raise NodeFailureError("讨论会议没有参会者")
        charter = _charter(mtg)
        segments = _feedback_segments(mtg)             # 早期阶段收到的用户反馈/插话
        # 一个参会者把立场写成散文，不该让整步失败、开人工门；逐人补问后按无特别要求降级。
        await speak_many_resilient(mtg, [
            {"participant": member, "kind": "position", "turn_kind": "position",
             "charter": charter, "segments": segments, "instruction": POSITION_INSTRUCTION,
             "structured": _validate_position, "turn_round": mtg.meeting_round()}
            for member in members], purpose="立场简报",
            fallback=lambda call, error: {
                "must": [], "risks": [], "questions": [],
                "route": "该角色没有按格式返回立场简报，按无特别要求记录"})
        return advance()


    async def _speak_stances(self, mtg, members, *, view, charter: str, instruction: str,
                             indexes: list[str], round_no: int, kind: str) -> list[dict]:
        """让所有参会者对 `indexes` 表态；个别参会者输出走形时逐人补问，仍不行按中立记录。

        表态这一步（`stances` 与 `restance`）是讨论最容易被打断的地方：一个参会者把
        `stances` 写成别的形状，整步就会失败、重试三次、开人工门，整场讨论停住。
        所以先把失败限制在单个参会者身上，最差也留一条「中立（待复核）」的记录继续跑。
        """
        from app.engine.events import emit  # 延迟导入：避免引擎模块在导入期牵动会议

        calls = [
            {"participant": member, "kind": kind, "turn_kind": kind, "charter": charter,
             "segments": view, "instruction": instruction,
             "structured": _validate_stances(indexes), "turn_round": round_no}
            for member in members]
        try:
            return await speak_many(mtg, calls)
        except CallOutputError as exc:
            await emit(mtg.run_id, "node_log", mtg.node_id,
                       {"level": "warn",
                        "message": f"有参会者的表态没按格式返回（{exc}），改为逐人补问"})
        results: list[dict] = []
        for call in calls:
            try:
                results.append(await speak(mtg, **call))
            except CallOutputError as per_member:
                await emit(mtg.run_id, "node_log", mtg.node_id,
                           {"level": "warn",
                            "message": f"{call['participant']['display_name']}："
                                       f"表态仍未按格式返回（{per_member}），按中立记录"})
                results.append({"data": {"stances": [
                    {"index": index, "level": 4,
                     "reason": "模型没有按格式返回表态，按「需要更多信息」记录（待复核）"}
                    for index in indexes]}})
        return results

    async def step_stances(self, mtg):
        members = mtg.participants("participant")
        open_points = _open_points(_points(mtg))
        if len(members) <= 1:
            # 只有一名参会者：立场即共识，不经过表态和交锋；结论写他自己的立场，不写占位文案
            stance = ""
            if members:
                found = store.find_turn(mtg.meeting_id, phase="positions",
                                        round=mtg.meeting_round(), kind="position",
                                        speaker_id=members[0]["id"])
                if found:
                    data = found.get("data") or {}
                    stance = (str(data.get("route") or "").strip()
                              or found["content"][:200])
            conclusion = (f"唯一参会者的立场：{stance}" if stance else "唯一参会者的立场")
            for point in open_points:
                _close(mtg, point["index"], "agreed", conclusion, "只有一名参会者")
            await _ledger_updated(mtg)
            return advance("reopen")
        charter = _charter(mtg)
        view = _stance_view(mtg)
        indexes = [point["index"] for point in open_points]
        results = await self._speak_stances(
            mtg, members, view=view, charter=charter, instruction=STANCE_INSTRUCTION,
            indexes=indexes, round_no=mtg.meeting_round(), kind="stance")
        ignored: list[str] = []
        for member, result in zip(members, results, strict=False):
            ignored += _apply_stances(mtg, member, result["data"])
        await _log_ignored_new_points(mtg, ignored)
        _settle_round(mtg)
        remaining = _open_points(_points(mtg))
        await _ledger_updated(mtg)
        mtg.reset_builder()                           # 账本变了，下一次调用以新账本为基线
        if not remaining:
            mtg.set_state(consensus_reason="all_closed")
            return advance("consensus")
        mtg.set_state(stance_snapshot=snapshot(remaining), stall=0, exchange_done=[], exchanges={})
        return advance()


    def _save_proposal(self, mtg, draft: str, notes: str = "",
                       revision: bool = False) -> dict:
        """先校验模型写的正文，再由程序在末尾附上决策点索引与待确认问题。

        程序追加的两节会让"正文够长"变得廉价，所以正文必须自己具备六个必需章节；
        修订版还必须写明修改说明。
        """
        raw = draft.strip()
        # 长度下限按模型自己写的正文算：补出来的标题不能把「空稿」撑成合格稿。
        issues = [] if len(raw) >= 100 else ["正文过短，请给出完整的建设方案"]
        draft, filled = proposal.ensure_sections(raw, revision=revision)
        if filled:
            # 补标题而不是整份打回：真机上模型改写时经常只回改动段落，
            # 少一两个标题就让方案永远「未通过」，讨论无法收敛。
            # 「修改说明」同样补占位，不再用硬失败把整步打回。
            mtg.set_state(missing_sections=filled)
        if issues:
            raise NodeFailureError("建设方案正文校验未通过：" + "；".join(issues))
        points = _points(mtg)
        body = proposal.compose(draft, points=points,
                                clarifications=mtg.state().get("clarifications") or [])
        issues = validate_artifact("proposal", body)
        if issues:
            raise NodeFailureError("建设方案校验未通过：" + "；".join(issues))
        record = write_artifact(mtg.run_id, "proposal", body, created_by="facilitator",
                                inputs=["idea", "discussion"], status="draft")
        self._write_minutes(mtg, notes)
        mtg.set_state(proposal_version=record["version"])
        return record


    def _write_minutes(self, mtg, notes: str = "") -> dict:
        extra = [("复核遗留意见", notes)] if notes else []
        record = minutes.write_minutes(
            mtg.run_id, kind="discussion", created_by="facilitator", inputs=["idea"],
            meeting=mtg.meeting(), participants=mtg.participants(), points=_points(mtg),
            turns=store.list_turns(mtg.meeting_id, limit=100_000), extra_sections=extra)
        mtg.set_state(minutes_version=record["version"])    # 纪要接口按会议记下的版本取
        return record


    def _finish(self, mtg):
        points = _points(mtg)
        deferred = [point for point in points if point["status"] == DEFERRED]
        summary = (f"讨论会议完成：{len(points)} 个决策点，{len(deferred)} 个待确认，"
                   f"共 {mtg.meeting_round()} 轮")
        return done(summary, artifact=latest_artifact(mtg.run_id, "proposal"),
                    minutes=latest_artifact(mtg.run_id, "discussion"),
                    decision_points=len(points), deferred=len(deferred),
                    rounds=mtg.meeting_round())
