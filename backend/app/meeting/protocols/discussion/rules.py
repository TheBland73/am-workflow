"""重新表态与轮次共识：改写状态机的那两步。"""
from __future__ import annotations

from app.meeting import store
from app.meeting.checkpoints import record_auto_decision
from app.meeting.protocols.base import advance, suspend
from app.meeting.rules import (
    DEFERRED,
    defer_need_info,
    relax,
    snapshot,
    to_rule,
)

from .constants import (
    _ROUND_KINDS,
    CONSENSUS_OPTIONS,
    CONSENSUS_TITLES,
    RESTANCE_INSTRUCTION,
)
from .state import (
    _accounted_points,
    _apply_stances,
    _charter,
    _close,
    _conclusion_of,
    _consensus_description,
    _ledger_updated,
    _log_ignored_new_points,
    _open_brief,
    _open_points,
    _points,
    _rounds_max,
    _settle_round,
    _view,
    _voters,
)


class RuleSteps:
    """重新表态与轮次共识。"""



    async def step_restance(self, mtg):
        members = mtg.participants("participant")
        round_no = mtg.meeting_round()
        params = mtg.params()
        if not _open_points(_points(mtg)):
            # 全部了结（如裁决或结算关掉了最后的点）：不再向模型要一次"对零个点重新表态"的回复
            mtg.set_state(consensus_reason="all_closed")
            return advance("consensus")
        charter, view = _charter(mtg), _view(mtg, _ROUND_KINDS)
        results = await self._speak_stances(
            mtg, members, view=view, charter=charter, instruction=RESTANCE_INSTRUCTION,
            indexes=[point["index"] for point in _open_points(_points(mtg))],
            round_no=round_no, kind="restance")
        ignored: list[str] = []
        for member, result in zip(members, results, strict=False):
            ignored += _apply_stances(mtg, member, result["data"])
        await _log_ignored_new_points(mtg, ignored)
        outcome = _settle_round(mtg)
        # 闭合规则是"主持人裁决"：跨轮累计的交锋次数已满、重新表态之后仍未了的，
        # 由主持人裁决（详设 §7.4 的轮次顺序：交锋 → 重新表态 → 闭合计算）
        if str(params.get("closure_rule") or "no_objection") == "facilitator_rules":
            used_up = to_rule(_points(mtg), mtg.state().get("exchanges") or {},
                              int(params.get("exchanges_per_point") or 2))
            if used_up:
                await self._rule(mtg, used_up)
                mtg.reset_builder()                   # 裁决改写了账本，下一次调用以新账本为基线
        # 信息缺口不是分歧：交锋次数用完后仍全员「需要更多信息」的点转待定，
        # 不再占用后续轮次；它们会如实进入方案的「待确认问题」。
        for index in defer_need_info(_points(mtg), _voters(mtg),
                                     mtg.state().get("exchanges") or {},
                                     int(params.get("exchanges_per_point") or 2)):
            _close(mtg, index, DEFERRED, "缺少必要信息，待确认",
                   "交锋次数用完后仍全员停在「需要更多信息」，不再空转轮次")
        remaining = _open_points(_points(mtg))
        await _ledger_updated(mtg)
        mtg.reset_builder()                           # 结算可能关闭了决策点
        if not remaining:
            mtg.set_state(consensus_reason="all_closed")
            return advance("consensus")
        stall = 0 if outcome["changed"] else int(mtg.state().get("stall") or 0) + 1
        mtg.set_state(stall=stall)
        # 轮次上限先于“全程人审”：到限时把具体原因告诉人，而不是一律写 round_end
        if round_no >= int(mtg.state().get("rounds_limit") or _rounds_max(mtg)):
            mtg.set_state(consensus_reason="rounds_max")
            return advance("consensus")
        if mtg.decider("consensus") == "human":       # 全程人审：每轮结束都由人判
            mtg.set_state(consensus_reason="round_end")
            return advance("consensus")
        if stall >= int(params.get("stall_rounds") or 2):
            mtg.set_state(consensus_reason="stall")
            return advance("consensus")
        # 进入下一轮：账本快照会更新，这是预期内的变化，不该报冻结段被改。
        # 交锋次数跨轮累计，这里不清 exchanges
        store.update_meeting(mtg.meeting_id, round=round_no + 1)
        mtg.set_state(stance_snapshot=snapshot(remaining), exchange_done=[])
        mtg.reset_builder()
        return advance("exchange")


    async def step_consensus(self, mtg):
        points = _accounted_points(mtg)
        open_points = _open_points(points)
        decider = mtg.decider("consensus")
        reason = str(mtg.state().get("consensus_reason")
                     or ("all_closed" if not open_points else "stall"))
        if not open_points and decider != "human":
            return advance()                          # 程序判定：全部了结，直接成稿
        if open_points and decider in ("program", "program_fallback"):
            # 程序判定（L2/L3）：先按"无反对即可"了结，仍不行的记为待定。
            # L2 的 consensus 以前名不副实——标着 program 却照样挂起等人；现在真正按程序收口。
            outcome = relax(points, _voters(mtg))
            by_index = {point["index"]: point for point in points}
            for index in outcome["agreed"]:
                _close(mtg, index, "agreed", _conclusion_of(by_index[index]),
                       "全自动模式下按“无反对即可”了结")
            for index in outcome["deferred"]:
                _close(mtg, index, DEFERRED, "各方未达成一致，待用户决定")
            await record_auto_decision(
                mtg, "consensus", decided_by="program", title="轮次共识由程序判定",
                decision={"action": "approve", "option": "relax", **outcome},
                payload={"reason": reason})
            await _ledger_updated(mtg)
            mtg.reset_builder()
            return advance()
        # 认领过的处置（认领与记录同一事务）：按记录重放结果，不重新开一扇门、不丢人的决定。
        record = mtg.gate_disposition()
        decision = None
        if record is not None and record.get("kind") == "consensus":
            option = str(record.get("option") or "continue")
            guidance = str(record.get("feedback") or "")
            replay_round = record.get("round")
        else:
            decision = mtg.decision()
            if decision is None:
                return suspend(await mtg.open_checkpoint(
                    "consensus", title=CONSENSUS_TITLES.get(reason, "轮次共识"),
                    description=_consensus_description(mtg, open_points, reason),
                    payload={"reason": reason, "round": mtg.meeting_round(),
                             "options": CONSENSUS_OPTIONS,
                             "open": [_open_brief(point) for point in open_points]}))
            data = decision["data"] or {}
            option = str(data.get("option") or ("integrate" if decision["action"] == "approve"
                                                else "continue"))
            guidance = str(decision.get("feedback") or "")
            replay_round = None
        if option == "continue" and not open_points:
            # 全部了结时没有可继续讨论的点：忽略"继续讨论"，直接成稿
            if decision is not None:
                mtg.ack_decision(decision, disposition={"kind": "consensus", "option": option})
            mtg.set_state(consensus_reason=None, gate_disposition=None)
            return advance()
        if option == "continue":
            # 再讨论一轮：指导语作为一条用户发言进入纪要，算在下一轮里
            following = int(replay_round) if replay_round else mtg.meeting_round() + 1
            # 断点保护：指导语已经落盘就不再重复写（按轮次与内容去重，复议分支的记法）
            existing = {turn["content"] for turn in store.round_turns(
                mtg.meeting_id, round=following, kinds=["user_guidance"])}
            if guidance not in existing:
                store.add_turn(mtg.meeting_id, round=following, phase="consensus",
                               speaker_id=None, speaker_name="用户", kind="user_guidance",
                               content=guidance)
            store.update_meeting(mtg.meeting_id, round=following)
            if decision is not None:
                mtg.ack_decision(decision, disposition={
                    "kind": "consensus", "option": option, "round": following,
                    "feedback": guidance})
            mtg.set_state(consensus_reason=None, stall=0, exchange_done=[], exchanges={},
                          stance_snapshot=snapshot(open_points),
                          rounds_limit=max(_rounds_max(mtg), following),
                          gate_disposition=None)
            mtg.reset_builder()
            return advance("exchange")
        if option == "delegate" and open_points:
            await self._rule(mtg, [point["index"] for point in open_points])
            mtg.reset_builder()
        else:
            for point in open_points:                 # 带着分歧整合：未了结的记为待定
                _close(mtg, point["index"], DEFERRED, "各方未达成一致，待用户决定")
            await _ledger_updated(mtg)
            mtg.reset_builder()
        if decision is not None:
            mtg.ack_decision(decision, disposition={"kind": "consensus", "option": option})
        mtg.set_state(consensus_reason=None, gate_disposition=None)
        return advance()
