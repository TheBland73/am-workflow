"""讨论协议（详设 §7）——包入口。

十三个 step 的含义见 `docs/architecture/03-会议式流程.md`。分工：

    constants   提示词与词表
    validators  结构化输出校验
    state       状态视图与记账（不调模型）
    roster      名单、立场、初稿保存
    rules       重新表态与轮次共识
    __init__    调 `speak` 的各步 + `DiscussionProtocol` 组装 + 重导出

为什么调 `speak` 的方法必须留在这个文件：测试会把 `discussion.speak` 打桩
（`backend/tests/test_discussion_protocol.py:1377`），只有函数 globals 里的名字被换掉才生效。
"""
# ruff: noqa: F401
# 本模块是包的对外面：重导出子模块的名字，保证拆分前后 `discussion.X` 都取得到。
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable

from app.artifacts.store import (
    latest_artifact,
    parse_front_matter,
    read_artifact,
    strip_outer_fence,
    write_artifact,
)
from app.conversation.builder import Segment
from app.engine.events import emit
from app.engine.runners import NodeFailureError
from app.engine.templates import role_library, role_suits_meeting, role_template
from app.engine.validate import validate_artifact
from app.meeting import minutes, proposal, render, store
from app.meeting.calls import forget_turn, meeting_input_budget, reuse_or_speak, speak
from app.meeting.checkpoints import record_auto_decision
from app.meeting.protocols.base import MeetingProtocol, advance, done, register_protocol, suspend
from app.meeting.rules import (
    DEFERRED,
    LEVEL_NAMES,
    OPEN_STATUSES,
    rank_speakers,
    relax,
    settle,
    snapshot,
    to_rule,
)
from app.meeting.speak_extra import speak_many_resilient

from .constants import (
    _EXCHANGE_KINDS,
    _FEEDBACK_KINDS,
    _ROUND_KINDS,
    AGENDA_INSTRUCTION,
    ANSWER_INSTRUCTION,
    BRIEF_INSTRUCTION,
    CHECK_INSTRUCTION,
    CLOSURE_TEXT,
    CONSENSUS_OPTIONS,
    CONSENSUS_TITLES,
    MODE_NAMES,
    POSITION_INSTRUCTION,
    PROPOSAL_INSTRUCTION,
    PROPOSAL_SECTIONS,
    REASON_TEXT,
    REOPEN_INSTRUCTION,
    RESTANCE_INSTRUCTION,
    REVISE_INSTRUCTION,
    REVISION_INSTRUCTION,
    ROSTER_INSTRUCTION,
    RULING_INSTRUCTION,
    SOURCE_NAMES,
    STANCE_INSTRUCTION,
    SUMMARY_INSTRUCTION,
    Validator,
)
from .roster import RosterSteps
from .rules import RuleSteps
from .state import (
    _accounted_points,
    _apply_stances,
    _artifact_body,
    _can_join_discussion,
    _charter,
    _close,
    _conclusion_of,
    _consensus_description,
    _facilitator,
    _feedback_segments,
    _ledger_updated,
    _log_ignored_new_points,
    _mark,
    _open_brief,
    _open_points,
    _points,
    _positions,
    _proxy,
    _proxy_needed,
    _roster_description,
    _rounds_max,
    _settle_round,
    _stance_view,
    _view,
    _voters,
    _write_charter,
)
from .validators import (
    _INDEX_ALIASES,
    _LEVEL_ALIASES,
    _LEVEL_WORDS,
    _coerce_level,
    _need,
    _normalize_stances,
    _validate_agenda,
    _validate_answers,
    _validate_brief,
    _validate_check,
    _validate_position,
    _validate_reopen,
    _validate_roster,
    _validate_rulings,
    _validate_stances,
    _validate_summaries,
)

__all__ = [
    "AGENDA_INSTRUCTION", "ANSWER_INSTRUCTION", "BRIEF_INSTRUCTION", "CHECK_INSTRUCTION",
    "CLOSURE_TEXT", "CONSENSUS_OPTIONS", "CONSENSUS_TITLES", "MODE_NAMES",
    "POSITION_INSTRUCTION", "PROPOSAL_INSTRUCTION", "PROPOSAL_SECTIONS", "REASON_TEXT",
    "REOPEN_INSTRUCTION", "RESTANCE_INSTRUCTION", "REVISE_INSTRUCTION", "REVISION_INSTRUCTION",
    "ROSTER_INSTRUCTION", "RULING_INSTRUCTION", "SOURCE_NAMES", "STANCE_INSTRUCTION",
    "SUMMARY_INSTRUCTION", "_EXCHANGE_KINDS", "_FEEDBACK_KINDS", "_INDEX_ALIASES",
    "_LEVEL_ALIASES", "_LEVEL_WORDS", "_ROUND_KINDS", "DiscussionProtocol",
    "Validator", "_accounted_points", "_apply_stances", "_artifact_body",
    "_can_join_discussion", "_charter", "_close", "_coerce_level",
    "_conclusion_of", "_consensus_description", "_facilitator", "_feedback_segments",
    "_ledger_updated", "_mark", "_need", "_normalize_stances",
    "_open_brief", "_open_points", "_points", "_positions",
    "_proxy", "_proxy_needed", "_roster_description", "_rounds_max",
    "_settle_round", "_stance_view", "_validate_agenda", "_validate_answers",
    "_validate_brief", "_validate_check", "_validate_position", "_validate_reopen",
    "_validate_roster", "_validate_rulings", "_validate_stances", "_validate_summaries",
    "_view", "_voters", "_write_charter",
]


@register_protocol
class DiscussionProtocol(RuleSteps, RosterSteps, MeetingProtocol):
    """引擎掌控流程，模型只负责内容。"""

    name = "discussion"

    steps = ("prepare", "clarify", "roster", "positions", "agenda", "stances", "exchange",
             "summary", "restance", "consensus", "reopen", "draft", "check")

    async def step_prepare(self, mtg):
        if _facilitator(mtg) is None:
            template = role_template("facilitator")
            store.add_participant(mtg.meeting_id, role_key="facilitator",
                                  display_name=template["name"], mode="facilitator",
                                  system_prompt=template["system_prompt"])
        if _proxy_needed(mtg) and _proxy(mtg) is None:
            template = role_template("requester_proxy")
            store.add_participant(mtg.meeting_id, role_key="requester_proxy",
                                  display_name=template["name"], mode="proxy",
                                  system_prompt=template["system_prompt"])
        if mtg.state().get("brief"):
            return advance()                          # 简报已经写过（续开时）
        materials, _truncated = mtg.materials()       # 截断说明已由 read_materials 附在文本里
        segments = []
        if materials:
            segments.append(Segment("append", f"## 背景材料\n{materials}", name="背景材料"))
        result = await reuse_or_speak(
            mtg, f"brief:{mtg.meeting_round()}", participant=_facilitator(mtg),
            kind="brief", turn_kind="brief", segments=segments, structured=_validate_brief,
            turn_round=mtg.meeting_round(),
            instruction=f"## 想法原文\n{(mtg.ctx.idea or '').strip()}{BRIEF_INSTRUCTION}")
        brief = result["data"]["brief"].strip()
        questions = [str(item).strip() for item in result["data"].get("questions") or []
                     if str(item).strip()]
        write_artifact(mtg.run_id, "idea",
                       f"# 想法\n\n{(mtg.ctx.idea or '').strip()}\n\n"
                       f"---\n\n# 想法简报\n\n{brief}\n",
                       created_by="facilitator", inputs=["idea"], status="approved")
        await emit(mtg.run_id, "artifact_written", mtg.node_id,
                   latest_artifact(mtg.run_id, "idea"))
        mtg.set_state(brief=brief, questions=questions)
        return advance()

    async def step_clarify(self, mtg):
        state = mtg.state()
        if "clarifications" in state:
            return advance()
        questions = state.get("questions") or []
        if not questions:
            mtg.set_state(clarifications=[])
            return advance()
        listing = "\n".join(f"{number}. {question}"
                            for number, question in enumerate(questions, start=1))
        if mtg.decider("clarify") == "proxy":
            proxy = _proxy(mtg)
            rows = [{"text": "", "source": ""} for _ in questions]   # 没有代理可用：全部记为假设
            if proxy is not None:
                materials, _truncated = mtg.materials()
                segments = ([Segment("append", f"## 背景材料\n{materials}", name="背景材料")]
                            if materials else [])
                rows = (await reuse_or_speak(
                    mtg, f"clarify_answer:{mtg.meeting_round()}",
                    participant=proxy, kind="answer", turn_kind="answer", segments=segments,
                    instruction=f"{ANSWER_INSTRUCTION}\n\n## 待澄清的问题\n{listing}",
                    structured=_validate_answers(len(questions)),
                    turn_round=mtg.meeting_round()))["data"]["answers"]
            clarifications = []
            for question, row in zip(questions, rows, strict=False):
                text = str(row.get("text") or "").strip()
                evidence = str(row.get("source") or "").strip()
                if text and evidence:
                    clarifications.append({"question": question, "answer": text,
                                           "source": "proxy", "evidence": evidence})
                else:                                  # 没有出处的回答：标为假设
                    # 校验器保证每一条回答都有非空 text，这里不必再判空
                    clarifications.append({
                        "question": question, "source": "assumption", "evidence": "",
                        "answer": f"{text}（没有出处，按假设处理）"})
            await record_auto_decision(
                mtg, "clarify", decided_by="proxy" if proxy else "program",
                decision={"action": "approve", "answered": len(questions),
                          "assumptions": sum(1 for item in clarifications
                                             if item["source"] == "assumption")},
                title="澄清问题已回答", dedupe=True)
            mtg.set_state(clarifications=clarifications)
            return advance()
        decision = mtg.decision()
        if decision is None:
            return suspend(await mtg.open_checkpoint(
                "clarify", title="请回答几个澄清问题", description=listing,
                payload={"questions": questions}))
        answers = [str(item).strip() for item in decision["data"].get("answers") or []]
        clarifications = []
        # 断点保护：回答已经落盘就不再重复写（按轮次与内容去重，复议分支的记法）
        existing = {turn["content"] for turn in store.round_turns(
            mtg.meeting_id, round=mtg.meeting_round(), kinds=["answer"])}
        for number, question in enumerate(questions, start=1):
            text = answers[number - 1] if number <= len(answers) else ""
            if text:
                source = "user"
            else:
                text, source = "用户没有回答，按假设处理", "assumption"
            clarifications.append({"question": question, "answer": text,
                                   "source": source, "evidence": ""})
            content = f"问：{question}\n答：{text}"
            if content not in existing:
                store.add_turn(mtg.meeting_id, round=mtg.meeting_round(), phase="clarify",
                               speaker_id=None, speaker_name="用户", kind="answer",
                               content=content)
        # 澄清结果与决定认领一次写完：旧的"结果入状态、再单独 ack"两步之间被杀，
        # 决定会永久滞留，后面的共识步会把它误当成还没消费的决定
        mtg.set_state(clarifications=clarifications, handled_gate_id=decision["gate_id"])
        return advance()

    async def _propose(self, mtg, spec: dict, low: int, high: int) -> None:
        """名单的优先级：用户点名 > 主持人在人数要求内挑选。结果写成参会者。"""
        library = {row["role_key"]: row for row in role_library()}
        attempt = 0                                 # 用户点名不经过提议发言，没有复用键
        if spec.get("role_keys"):
            configured = [str(key) for key in spec["role_keys"]]
            problems = [f"已不存在：{key}" for key in configured if key not in library]
            problems += [f"不适合参加讨论会议：{key}" for key in configured
                         if key in library and not role_suits_meeting(library[key], "discussion")]
            if problems:
                raise NodeFailureError("运行级配置点名的参会角色有问题：" + "；".join(problems)
                                  + "，请修改运行级配置", fatal=True)
            picked = [{"role_key": key, "display_name": library[key]["name"], "reason": "用户指定"}
                      for key in configured]
            source = "user"
        else:
            offered = [row for row in library.values() if _can_join_discussion(row)]
            listing = "\n".join(f"- {row['role_key']}｜{row['name']}｜"
                               f"{row['meta'].get('description') or ''}" for row in offered)
            count_text = f"请正好挑选 {low} 名" if low == high else f"请挑选 {low} 到 {high} 名"
            segments = [Segment("append", f"## 想法\n{mtg.ctx.idea or ''}\n\n"
                                          f"## 想法简报\n{mtg.state().get('brief') or ''}",
                                name="想法与简报"),
                        Segment("append", f"## 角色库（可以从中挑选）\n{listing}", name="角色库")]
            feedback = mtg.state().get("roster_feedback")
            if feedback:
                segments.append(Segment("append", f"## 用户对上一份名单的意见\n{feedback}",
                                        name="名单意见"))
            # 提议按"第几次"区分：人驳回后同轮重提是新的发言，不能复用上一份被驳回的提议
            attempt = int(mtg.state().get("roster_attempt") or 0) + 1
            picked = (await reuse_or_speak(
                mtg, f"roster_proposal:{mtg.meeting_round()}:{attempt}",
                participant=_facilitator(mtg), kind="roster", turn_kind="roster_proposal",
                segments=segments, instruction=f"{ROSTER_INSTRUCTION}\n{count_text}。",
                structured=_validate_roster(library, low, high),
                turn_round=mtg.meeting_round()))["data"]["participants"]
            source = "moderator"
        normalized: list[dict] = []
        for row in picked:
            key = str(row.get("role_key") or "")
            template = library.get(key)
            display = str(row.get("display_name")
                          or (template["name"] if template else "")).strip()
            normalized.append({**row, "role_key": key or None, "display_name": display})
        existing = {(row["mode"], row["role_key"], row["display_name"])
                    for row in mtg.participants()}
        for row in normalized:
            key = str(row.get("role_key") or "")
            template = library.get(key)
            display = str(row.get("display_name") or "").strip()
            if ("participant", key or None, display) in existing:
                continue                       # 上次运行已经建过这行（崩溃重入），不重复建
            store.add_participant(
                mtg.meeting_id, role_key=key or None,
                display_name=display,
                mode="participant",
                system_prompt=template["system_prompt"] if template
                else str(row.get("persona") or ""),
                source=source, expertise=list((template or {}).get("meta", {}).get("tags") or []))
            existing.add(("participant", key or None, display))
        mtg.set_state(roster=normalized, roster_source=source, roster_attempt=attempt)

    async def step_agenda(self, mtg):
        if mtg.state().get("agenda_done"):
            return advance()
        facilitator = _facilitator(mtg)
        # 断点保护：模型这一步已落盘就复用，不重复调用；决策点按位置编号，重写幂等
        found = store.find_turn(mtg.meeting_id, phase=mtg.meeting()["phase"],
                                round=mtg.meeting_round(), kind="agenda",
                                speaker_id=facilitator["id"])
        data = found["data"] if found else (await speak(
            mtg, facilitator, kind="agenda", turn_kind="agenda",
            charter=_charter(mtg), segments=_positions(mtg),
            instruction=AGENDA_INSTRUCTION, structured=_validate_agenda,
            turn_round=mtg.meeting_round()))["data"]
        for offset, item in enumerate(data["points"]):
            store.upsert_decision_point(
                mtg.meeting_id, f"D{offset + 1}", title=item["title"].strip(),
                question=str(item.get("question") or ""),
                options_json=list(item.get("options") or []),
                raised_by=str(item.get("raised_by") or ""), origin_round=mtg.meeting_round())
        mtg.set_state(agenda_done=True)
        await _ledger_updated(mtg)
        return advance()

    async def step_exchange(self, mtg):
        members = mtg.participants("participant")
        round_no = mtg.meeting_round()
        charter = _charter(mtg)
        by_id = {member["id"]: member for member in members}
        finished = set(mtg.state().get("exchange_done") or [])
        exchanges = dict(mtg.state().get("exchanges") or {})
        for point in _open_points(_points(mtg)):
            ranked = rank_speakers(point, [member["id"] for member in members])
            claimer = by_id[ranked[0]]
            # 质疑者从最反对的一端开始按轮换；人数多于轮次时按环取，不会越界。
            # 只有一名参会者时表态步直接了结、不进交锋，所以这里 opponents 一定非空。
            opponents = [voter for voter in reversed(ranked) if voter != ranked[0]]
            subject = f"决策点 {point['index']}「{point['title']}」：{point['question']}"
            mark = f"{point['index']}@{round_no}"
            opponent = opponents[(round_no - 1) % len(opponents)]
            challenger = by_id[opponent]
            instructions = {
                "claim": f"关于{subject}，请主张你支持的立场，给出理由和依据。只写一段话。",
                "challenge": (f"关于{subject}，请质疑刚才的主张：指出它站不住的地方并给出理由；"
                              "如果你的立场不同，说明你支持什么。只写一段话。"),
                "respond": (f"关于{subject}，请回应刚才的质疑：采纳并说明你如何调整立场，"
                            "或不采纳并说明理由。只写一段话。"),
            }
            for kind, speaker in (("claim", claimer), ("challenge", challenger),
                                  ("respond", claimer)):
                if f"{mark}:{kind}" in finished:
                    continue
                # 认领式复用：发言落盘、编号还没写上时被杀，重入按发言行找回这一段
                await reuse_or_speak(
                    mtg, f"exchange:{round_no}:{point['index']}:{kind}",
                    participant=speaker, kind=kind, turn_kind=kind, charter=charter,
                    segments=_view(mtg, _EXCHANGE_KINDS),
                    decision_point_id=point["id"], turn_round=round_no,
                    instruction=instructions[kind])
                _mark(mtg, f"{mark}:{kind}")
            # 每轮每个未决点交锋一次，次数跨轮累计（详设 §7.4：达到规定次数仍未了结的交主持人裁决）
            exchanges[point["index"]] = int(exchanges.get(point["index"]) or 0) + 1
        mtg.set_state(exchanges=exchanges)
        return advance()

    async def step_summary(self, mtg):
        round_no = mtg.meeting_round()
        facilitator = _facilitator(mtg)
        open_indexes = [point["index"] for point in _open_points(_points(mtg))]
        if not open_indexes:                          # 没有未决点（全部了结后"继续讨论"）：跳过
            return advance()
        found = store.find_turn(mtg.meeting_id, phase="summary", round=round_no,
                                kind="exchange_summary", speaker_id=facilitator["id"])
        data = found["data"] if found else (await speak(
            mtg, facilitator, kind="exchange_summary", turn_kind="exchange_summary",
            charter=_charter(mtg), segments=_view(mtg, _EXCHANGE_KINDS),
            instruction=SUMMARY_INSTRUCTION, structured=_validate_summaries(open_indexes),
            turn_round=round_no))["data"]
        index_of = {point["index"]: point["id"] for point in _points(mtg)}
        for row in data["summaries"]:
            if str(row["index"]) in index_of:
                store.update_decision_point(index_of[str(row["index"])],
                                            exchange_summary=str(row["summary"]).strip())
        mtg.reset_builder()                           # 交锋摘要写进了账本，下一次调用以新账本为基线
        return advance()

    async def _rule(self, mtg, indexes: list[str]) -> None:
        """请主持人为这些决策点裁决：写结论、理由，并记下保留的异议。"""
        facilitator = _facilitator(mtg)
        found = store.find_turn(mtg.meeting_id, phase=mtg.meeting()["phase"],
                                round=mtg.meeting_round(), kind="ruling",
                                speaker_id=facilitator["id"])
        data = found["data"] if found else (await speak(
            mtg, facilitator, kind="ruling", turn_kind="ruling", charter=_charter(mtg),
            segments=[render.ledger_segment(_points(mtg), round_no=mtg.meeting_round())],
            instruction=RULING_INSTRUCTION, structured=_validate_rulings(indexes),
            turn_round=mtg.meeting_round()))["data"]
        rulings = {str(row["index"]): row for row in data["rulings"]}
        for index in indexes:
            # 校验器保证 rulings 恰好覆盖这些决策点，取不到行的情况不会发生
            row = rulings[index]
            rationale = str(row["rationale"]).strip()
            dissent = str(row.get("dissent") or "").strip()
            if dissent:
                rationale = f"{rationale}（保留的异议：{dissent}）"
            _close(mtg, index, "ruled", str(row["conclusion"]).strip(), rationale)
        await _ledger_updated(mtg)

    async def step_reopen(self, mtg):
        state = mtg.state()
        feedback = str(state.get("reopen_feedback") or "").strip()
        if not feedback:
            return advance()
        facilitator = _facilitator(mtg)
        round_no = mtg.meeting_round()
        following = round_no + 1
        speaker = ("评审意见" if state.get("feedback_kind") in ("reroute", "reroute_self")
                   else "用户")
        # 断点保护：reopen 的回复已经落盘就复用；反馈发言也按轮次与内容去重
        found = store.find_turn(mtg.meeting_id, phase="reopen", round=round_no,
                                kind="reopen_plan", speaker_id=facilitator["id"])
        if found is None:
            existing = {turn["content"] for turn in store.round_turns(
                mtg.meeting_id, round=following, kinds=["user_feedback"])}
            if feedback not in existing:
                store.add_turn(mtg.meeting_id, round=following, phase="reopen",
                               speaker_id=None, speaker_name=speaker,
                               kind="user_feedback", content=feedback)
            data = (await speak(
                mtg, facilitator, kind="reopen", turn_kind="reopen_plan",
                charter=_charter(mtg),
                segments=[render.ledger_segment(_points(mtg), round_no=round_no),
                          Segment("append", f"## 需要处理的反馈\n{feedback}", name="反馈")],
                instruction=REOPEN_INSTRUCTION, structured=_validate_reopen,
                turn_round=round_no))["data"]
        else:
            data = found["data"]
        by_index = {point["index"]: point for point in _points(mtg)}
        number = len(by_index) + 1
        reopened = dict(state.get("reopen_rounds") or {})
        for row in data["points"]:
            index = str(row.get("index") or "").strip()
            if index in by_index:                     # 已有的决策点：置为复议中
                store.update_decision_point(by_index[index]["id"], status="reopened",
                                            conclusion="", closed_round=None)
                reopened[index] = following
            elif index:
                continue                              # 账本里没有的编号：不计入
            else:                                     # 反馈带出了账本里没有的问题：新建
                title = str(row.get("title") or "").strip()
                # 崩溃重入时这个点可能已经建过：同一发言人、同一轮、同名的问题不再重复建
                if any((point.get("title") or "").strip() == title
                       and point.get("raised_by") == speaker
                       and int(point.get("origin_round") or 0) == following
                       for point in by_index.values()):
                    continue
                store.upsert_decision_point(
                    mtg.meeting_id, f"D{number}", title=title,
                    question=str(row.get("question") or ""),
                    options_json=list(row.get("options") or []),
                    raised_by=speaker, origin_round=following)
                number += 1
        # 轮次与状态一次写完：分两次提交时，进程死在中间会让重入找不到上一轮的复议计划，
        # 把反馈与新建的决策点再做一遍、轮次再跳一级。
        # 反馈处理完之后才清空标记：模型调用或落盘失败重试时，这条反馈还在
        store.update_meeting(
            mtg.meeting_id, round=following,
            state_json={**mtg.state(), "stance_snapshot": {}, "exchange_done": [],
                        "exchanges": {}, "stall": 0, "consensus_reason": None,
                        "rounds_limit": None, "reopen_feedback": "",
                        "reopen_rounds": reopened, "gate_disposition": None})
        mtg.reset_builder()
        await _ledger_updated(mtg)
        return advance("stances")

    async def step_draft(self, mtg):
        previous = _artifact_body(mtg.run_id, "proposal")
        segments = [render.ledger_segment(_points(mtg), round_no=mtg.meeting_round()),
                    *_positions(mtg)]
        if previous:
            segments.append(Segment("append", f"## 上一版建设方案\n{previous}", name="上一版方案"))
        key = f"proposal_draft:{mtg.meeting_round()}"
        result = await reuse_or_speak(
            mtg, key,
            participant=_facilitator(mtg), kind="proposal_revise" if previous else "proposal",
            turn_kind="proposal", charter=_charter(mtg),
            segments=segments, turn_round=mtg.meeting_round(),
            instruction=REVISION_INSTRUCTION if previous else PROPOSAL_INSTRUCTION)
        try:
            self._save_proposal(mtg, strip_outer_fence(result["content"]),
                                revision=bool(previous))
        except NodeFailureError:
            forget_turn(mtg, key)        # 坏稿不再复用：重试要重新问模型
            raise
        return advance()

    async def step_check(self, mtg):
        state = mtg.state()
        check_round = int(state.get("check_round") or 1)
        limit = max(1, int(mtg.params().get("proposal_check_rounds") or 2))
        wanted = set(state.get("check_pending") or [])
        members = [member for member in mtg.participants("participant")
                   if not wanted or member["id"] in wanted]
        view = [render.ledger_segment(_points(mtg), round_no=mtg.meeting_round()),
                Segment("append", "## 建设方案（待复核）\n"
                        + _artifact_body(mtg.run_id, "proposal"), name="建设方案")]
        # 复核是最后一步：一个参会者输出走形不该让整场讨论打回重跑。
        # 逐人补问后仍不合格的按「无异议」降级（方案门与评议会兜底），并留 warn。
        results = await speak_many_resilient(mtg, [
            {"participant": member, "kind": "proposal_check", "turn_kind": "proposal_check",
             "charter": _charter(mtg), "segments": view, "instruction": CHECK_INSTRUCTION,
             "structured": _validate_check, "turn_round": check_round} for member in members],
            purpose="方案复核", fallback=lambda call, error: {"ok": True, "issues": []})
        flagged = [(member, result["data"]) for member, result in zip(members, results, strict=False)
                   if result["data"]["ok"] is False]
        if not flagged:
            return self._finish(mtg)
        notes = "\n".join(
            f"- {member['display_name']}（{issue.get('index') or '未标注决策点'}）："
            f"{issue.get('problem') or ''}"
            for member, data in flagged for issue in data.get("issues") or [])
        if check_round >= limit:                      # 复核轮次用完：遗留意见记进纪要，交给方案确认
            self._write_minutes(mtg, notes)
            mtg.set_state(review_notes=notes, check_pending=[])
            return self._finish(mtg)
        key = f"proposal_revise:{check_round}"
        result = await reuse_or_speak(
            mtg, key,
            participant=_facilitator(mtg), kind="proposal_revise", turn_kind="proposal_revise",
            charter=_charter(mtg), turn_round=check_round,
            segments=[*view, Segment("append", f"## 复核意见\n{notes}", name="复核意见")],
            instruction=REVISE_INSTRUCTION)
        try:
            self._save_proposal(mtg, strip_outer_fence(result["content"]), revision=True)
        except NodeFailureError:
            forget_turn(mtg, key)        # 坏稿不再复用：重试要重新问模型
            raise
        mtg.set_state(check_round=check_round + 1,
                      check_pending=[member["id"] for member, _data in flagged])
        return advance("check")                      # 只让提出意见的人再复核一遍
