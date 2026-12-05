"""评审协议（详设 §8）。

步骤依次是：
  intake    受理：带着反馈续开时，把用户的反馈整理成评审意见，直接进入回应
  prepare   准备：建参会者、定检查单、写章程
  points    先写要点：评审者只读想法、简报与账本，写下"我会重点查什么"
  review    独立评审（第 1 轮）或增量复审（第 2 轮起）
  merge     汇总分级：主席去重、定级别与分类、标注提出者与分歧
  respond   作者回应：逐条采纳或说明不采纳的理由；可以向需求方代理提问
  discuss   会议讨论：有分歧的和被反驳的条目，提出者辩护、主席定夺
  verdict   裁决：程序按分类与级别得出整体结论；退回时定点回流讨论会议
  revise    文字级修订：作者按仍然成立且被采纳的文字级意见出新版方案
  verify    验证修订：主席逐条确认改好没有；没改好的再试一轮
  report    写评审报告

引擎掌控流程：何时裁决、何时回流、哪些条目需要讨论，全由程序判定；模型只负责内容。
"""
# 本模块是包的对外面：重导出子模块的名字，保证拆分前后 `review.X` 都取得到。
# ruff: noqa: F401
# 本模块是包的对外面：重导出子模块的名字，保证拆分前后 `review.X` 都取得到。
from __future__ import annotations

from collections.abc import Callable

from app.artifacts.store import (
    latest_artifact,
    parse_front_matter,
    read_artifact,
    strip_outer_fence,
    write_artifact,
)
from app.conversation.builder import Segment
from app.db.base import session_scope
from app.db.models import NodeAttempt
from app.engine.events import emit
from app.engine.runners import NodeFailureError
from app.engine.templates import role_library, role_suits_meeting, role_template
from app.engine.validate import validate_artifact
from app.meeting import minutes, proposal, render, review_rules, store
from app.meeting.calls import forget_turn, meeting_input_budget, speak, speak_many
from app.meeting.calls import reuse_or_speak as _reuse_or_speak
from app.meeting.protocols.base import (
    MeetingProtocol,
    advance,
    done,
    register_protocol,
    reroute_or_escalate,
)

from .constants import (
    ANSWER_INSTRUCTION,
    AUTHOR_RESPONSE_INSTRUCTION,
    AUTHOR_REVISE_INSTRUCTION,
    MODE_NAMES,
    REVIEW_BRIEF_INSTRUCTION,
    REVIEW_DEFEND_INSTRUCTION,
    REVIEW_DELTA_INSTRUCTION,
    REVIEW_INSTRUCTION,
    REVIEW_INTAKE_INSTRUCTION,
    REVIEW_MERGE_INSTRUCTION,
    REVIEW_POINTS_INSTRUCTION,
    REVIEW_RULE_INSTRUCTION,
    REVIEW_WITH_POINTS_INSTRUCTION,
    REVISE_FILL_INSTRUCTION,
    REVISE_FILL_ROUNDS,
    REVISE_ROUND_INSTRUCTION,
    REVISE_SECTION_INSTRUCTION,
    REVISION_VERIFY_INSTRUCTION,
    Validator,
)
from .repair import (
    _fill_request,
    _merge_missing_sections,
    _missing_titles,
    _revise_failure_message,
    _revision_issues,
)
from .state import (
    _FILL_ORDER,
    _add_issues,
    _author,
    _by_mode,
    _chair,
    _changed_points,
    _charter,
    _charter_dict,
    _discussion,
    _done,
    _fill_reviewers,
    _finish_step,
    _first,
    _flow,
    _idea_segments,
    _issue_states,
    _issues,
    _ledger_points,
    _ledger_snapshot,
    _mark,
    _patch_round,
    _proposal_body,
    _proxy,
    _reviewers,
    _round_issues,
    _set_issues,
    _speaker_for,
    _step_key,
    _targets,
    _update_issue,
)
from .steps import ReviewSteps
from .validators import (
    _has_problem_rows,
    _validate_answers,
    _validate_checklist,
    _validate_focus,
    _validate_intake,
    _validate_merge,
    _validate_responses,
    _validate_review,
    _validate_rulings,
    _validate_verified,
)


def _family_hint(mtg) -> str:
    """详设 §8.1：没有一名评审者与讨论会议参会者属于不同家族时给一句提示。

    家族判定用 judge.family_of（与裁决模型异构默认同一套口径）；有异家族评审者、
    或有一侧的模型取不到时返回空。
    """
    from app.engine.judge import family_of
    from app.meeting.calls import _model_for
    discussion = _discussion(mtg)
    if discussion is None:
        return ""
    base = [row for row in store.list_participants(discussion["id"])
            if row.get("mode") in ("participant", "facilitator")]
    base_models = [model.model_name for model in (_model_for(row) for row in base)
                   if model is not None]
    reviewer_models = [model.model_name for model in (_model_for(row) for row in
                                                      mtg.participants("reviewer"))
                       if model is not None]
    if not base_models or not reviewer_models:
        return ""
    families = {family_of(name) for name in base_models}
    if any(family_of(name) not in families for name in reviewer_models):
        return ""
    return ("评审者与讨论会议的参会者全部同属一个模型家族，评审意见可能有自我偏好，"
            "建议复核；有异议可以在确认点上驳回")


async def _round_started(mtg) -> None:
    """每一轮只发一次 review_round_started：发过的轮次号记进状态，重入时不重复发。

    正常轮次在"准备"里发；用户驳回后进入的轮次从"受理"起步、跳过准备，由受理那一步发。
    """
    flow = _flow(mtg)
    if int(mtg.state().get("round_started") or 0) == flow:
        return
    mtg.set_state(round_started=flow)
    await emit(mtg.run_id, "review_round_started", mtg.node_id, {
        "meeting_id": mtg.meeting_id, "round": flow, "protocol": "review",
        "incremental": flow > 1,
        "rounds_max": int(mtg.params().get("rounds_max") or 3)})


# ---------------- 分段修订的辅助 ----------------
def _fill_segments(missing: list[str], draft: str, round_no: int) -> list[Segment]:
    """分节补写的输入：缺哪节就只写哪节的指令，每节一条；第二轮再说明只补剩下的。

    标题清单仍由 repair 的 `_fill_request` 产出（合并时按它逐节落位），
    逐节指令只补充"这一节该写什么"，两段拼在一起才构成一次分节改写。
    """
    sections = "\n".join(REVISE_SECTION_INSTRUCTION.format(section=title) for title in missing)
    head = REVISE_ROUND_INSTRUCTION.format(round_no=round_no) if round_no > 1 else ""
    body = "\n".join(part for part in (head, "## 分节改写要求", sections) if part)
    return [Segment("append", _fill_request(missing, draft), name="缺失章节"),
            Segment("append", body, name="分节要求")]


def _missing_suffix(draft: str) -> str:
    """报错文案末尾点名仍缺的章节：改稿的人一眼能看出还要补哪几节。"""
    missing = _missing_titles(draft)
    return f"\n方案修订后仍缺章节：{'、'.join(missing)}" if missing else ""


def _record_revise_usage(mtg, spoken: list[dict]) -> None:
    """把本轮修订的输出量与停止原因记到 attempt 上（成本归集与截断排查都看这两个字段）。

    口径：
    - tokens_out 取「agent 循环已累加的值」与「本轮各段发言自报 output_tokens 之和」的较大者。
      前者是真实累加，后者覆盖复用路径与假客户端（同一批 token 不重复计）。
    - finish_reason 记最后一次发言的停止原因，length 即被输出上限截断。
    """
    attempt_id = int(getattr(mtg.ctx, "attempt_id", 0) or 0)
    if not attempt_id:
        return
    tokens_out = sum(int(row.get("output_tokens") or 0) for row in spoken)
    stop_reason = str((spoken[-1] if spoken else {}).get("stop_reason") or "")
    with session_scope() as s:
        attempt = s.get(NodeAttempt, attempt_id)
        if attempt is None:
            return
        attempt.tokens_out = max(int(attempt.tokens_out or 0), tokens_out)
        if stop_reason:
            attempt.finish_reason = stop_reason[:40]


# ---------------- 协议 ----------------
@register_protocol
class ReviewProtocol(ReviewSteps, MeetingProtocol):
    name = "review"
    steps = ("intake", "prepare", "points", "review", "merge", "respond", "discuss",
             "verdict", "revise", "verify", "report")

    async def step_intake(self, mtg):
        if _done(mtg, "intake"):
            # 受理步的去向随轮次来源不同：反馈轮直接去回应，正常轮去准备；
            # 去向在受理入账时一并写进状态，崩溃重入按它走，不会把反馈轮带进完整重审
            return advance(mtg.state().get("intake_to") or "prepare")
        text = str(mtg.state().get("intake_feedback") or "").strip()
        if not text:
            _mark(mtg, "intake")
            return advance("prepare")
        if not mtg.participants("author"):            # 还没建过参会者：先补准备
            _mark(mtg, "intake")
            return advance("prepare")
        found = store.find_turn(mtg.meeting_id, phase="intake", round=_flow(mtg),
                                kind="review_intake", speaker_id=_chair(mtg)["id"])
        data = found["data"] if found else (await speak(
            mtg, _chair(mtg), kind="review_intake", turn_kind="review_intake",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 用户的反馈\n{text}", name="反馈")],
            instruction=REVIEW_INTAKE_INSTRUCTION, structured=_validate_intake,
            turn_round=_flow(mtg)))["data"]
        _add_issues_done = _add_issues(mtg, data["issues"], origin="user", round_no=_flow(mtg))
        for issue in _add_issues_done:
            if issue["origin"] == "user" and not issue.get("raised_by"):
                issue["raised_by"] = ["用户"]
        _finish_step(mtg, "intake", issues=_add_issues_done, intake_feedback="",
                     intake_to="respond")
        await _round_started(mtg)
        return advance("respond")

    # ---------- 准备 ----------
    async def step_prepare(self, mtg):
        if _done(mtg, "prepare"):
            return advance("points")
        if not read_artifact(mtg.run_id, "proposal"):
            raise NodeFailureError("评审会议需要建设方案工件，但方案还没有产出", fatal=True)
        if not _ledger_points(mtg):
            raise NodeFailureError("评审会议需要讨论会议的决策点账本，但账本是空的", fatal=True)
        await self._ensure_participants(mtg)
        hint = _family_hint(mtg)                      # 详设 §8.1 的评审者异家族检查
        mtg.set_state(family_hint=hint)
        if hint:
            await emit(mtg.run_id, "node_log", mtg.node_id,
                       {"level": "warn", "message": hint})
        state = mtg.state()
        if not state.get("checklist"):
            found = store.find_turn(mtg.meeting_id, phase="prepare", round=_flow(mtg),
                                    kind="review_brief", speaker_id=_chair(mtg)["id"])
            data = found["data"] if found else (await speak(
                mtg, _chair(mtg), kind="review_brief", turn_kind="review_brief",
                charter=_charter(mtg), segments=[], instruction=REVIEW_BRIEF_INSTRUCTION,
                structured=_validate_checklist, turn_round=_flow(mtg)))["data"]
            mtg.set_state(checklist=list(data["checklist"]))
        store.update_meeting(mtg.meeting_id, charter_json=_charter_dict(mtg))
        mtg.reset_builder()
        await _round_started(mtg)
        _patch_round(mtg, "prepare")
        return advance("points")


    async def step_merge(self, mtg):
        if _done(mtg, "merge"):
            return advance("respond")
        batch = list(mtg.state().get("review_batch") or [])
        if not batch:
            mtg.set_state(review_batch=[])
            _patch_round(mtg, "merge")
            return advance("respond")
        listing = "\n".join(
            f"- [{raw.get('severity')}/{raw.get('category')}] {raw.get('problem')}"
            f"（提出者：{'、'.join(raw.get('raised_by') or [])}）" for raw in batch)
        found = store.find_turn(mtg.meeting_id, phase="merge", round=_flow(mtg),
                                kind="review_merge", speaker_id=_chair(mtg)["id"])
        data = found["data"] if found else (await speak(
            mtg, _chair(mtg), kind="review_merge", turn_kind="review_merge",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 待汇总的评审意见\n{listing}", name="意见清单")],
            instruction=REVIEW_MERGE_INSTRUCTION, structured=_validate_merge,
            turn_round=_flow(mtg)))["data"]
        issues = _add_issues(mtg, data["issues"], origin="reviewer", round_no=_flow(mtg))
        _finish_step(mtg, "merge", issues=issues, review_batch=[])
        return advance("respond")

    async def step_respond(self, mtg):
        if _done(mtg, "respond"):
            return advance("discuss")
        targets = _targets(mtg, lambda issue: issue.get("standing", True)
                           and issue.get("accepted") is None)
        if not targets:
            _patch_round(mtg, "respond")
            return advance("discuss")
        ids = [issue["id"] for issue in targets]
        listing = "\n".join(
            f"- {issue['id']} [{issue.get('location') or '—'}] {issue['problem']}；"
            f"建议：{issue.get('suggestion') or '—'}" for issue in targets)
        found = store.find_turn(mtg.meeting_id, phase="respond", round=_flow(mtg),
                                kind="author_response", speaker_id=_author(mtg)["id"])
        data = found["data"] if found else (await speak(
            mtg, _author(mtg), kind="author_response", turn_kind="author_response",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 需要回应的评审意见\n{listing}", name="意见清单")],
            instruction=AUTHOR_RESPONSE_INSTRUCTION, structured=_validate_responses(ids),
            turn_round=_flow(mtg)))["data"]
        asked = {str(row["id"]): list(row.get("ask_requester") or []) for row in data["responses"]
                 if row.get("ask_requester")}
        proxy = _proxy(mtg)
        if asked and proxy is not None:
            questions = [question for rows in asked.values() for question in rows]
            listing = "\n".join(f"{number}. {question}"
                                 for number, question in enumerate(questions, start=1))
            found = store.find_turn(mtg.meeting_id, phase="respond", round=_flow(mtg),
                                    kind="answer", speaker_id=proxy["id"])
            answers = found["data"]["answers"] if found else (await speak(
                mtg, proxy, kind="answer", turn_kind="answer",
                segments=[Segment("append", f"## 待澄清的问题\n{listing}", name="问题")],
                instruction=ANSWER_INSTRUCTION, structured=_validate_answers(len(questions)),
                turn_round=_flow(mtg)))["data"]["answers"]
            qa_lines = []
            answer_iter = iter(answers)
            for issue_id, rows in asked.items():
                parts = []
                for _question in rows:
                    row = next(answer_iter, {})
                    parts.append(str(row.get("text") or "").strip() or "材料中没有说明")
                qa_lines.append(f"- {issue_id}：需求方代理的回答——" + "；".join(parts))
            follow_text = "\n".join(qa_lines)
            follow_ids = list(asked)
            # 再回应与第一次回应同为 author_response 调用，落盘类型分开：
            # 重入按类型各找各的，不会拿再回应顶替第一次回应，也不重复发言
            second = store.find_turn(mtg.meeting_id, phase="respond", round=_flow(mtg),
                                     kind="author_response_followup",
                                     speaker_id=_author(mtg)["id"])
            if second is None:
                second = await speak(
                    mtg, _author(mtg), kind="author_response",
                    turn_kind="author_response_followup",
                    charter=_charter(mtg),
                    segments=[Segment("append", f"## 需要回应的评审意见\n{follow_text}",
                                      name="需求方代理的回答")],
                    instruction=AUTHOR_RESPONSE_INSTRUCTION,
                    structured=_validate_responses(follow_ids), turn_round=_flow(mtg))
            by_id = {str(row["id"]): row for row in second["data"]["responses"]}
            for issue_id in follow_ids:
                row = by_id.get(issue_id) or {}
                _update_issue(mtg, issue_id, accepted=bool(row.get("accepted")),
                              response=str(row.get("reason") or "").strip()
                              or "需求方代理已回答")
            answered = set(follow_ids)
            for row in data["responses"]:
                if str(row["id"]) not in answered:
                    _update_issue(mtg, str(row["id"]), accepted=bool(row.get("accepted")),
                                  response=str(row.get("reason") or "").strip())
        else:
            for row in data["responses"]:
                _update_issue(mtg, str(row["id"]), accepted=bool(row.get("accepted")),
                              response=str(row.get("reason") or "").strip())
        _patch_round(mtg, "respond")
        return advance("discuss")

    async def step_discuss(self, mtg):
        if _done(mtg, "discuss"):
            return advance("verdict")
        if not bool(mtg.params().get("conference", True)):
            _patch_round(mtg, "discuss")
            return advance("verdict")
        discussed = set(mtg.state().get("discussed") or [])
        targets = _targets(mtg, lambda issue: issue.get("standing", True)
                           and (issue.get("disputed") or issue.get("accepted") is False)
                           and issue["id"] not in discussed)
        if not targets:
            _patch_round(mtg, "discuss")
            return advance("verdict")
        for issue in targets:
            speaker = _speaker_for(mtg, issue)
            if speaker is None:
                continue
            # 已辩护过的意见按发言行自证身份（每条辩护一个落盘类型，代理回答的记法）：
            # 重入不再重复发言，也没有"标记在发言提交之后单独写"的事务窗口。
            found = store.find_turn(mtg.meeting_id, phase=mtg.meeting()["phase"],
                                    round=_flow(mtg), kind=f"review_defend_{issue['id']}",
                                    speaker_id=speaker["id"])
            if found is not None:
                continue
            await speak(
                mtg, speaker, kind="review_defend", turn_kind=f"review_defend_{issue['id']}",
                charter=_charter(mtg),
                segments=[Segment("append",
                                  f"## 要辩护的意见\n{issue['id']}：{issue['problem']}；"
                                  f"执笔者的回应：{issue.get('response') or '未采纳'}",
                                  name="意见")],
                instruction=REVIEW_DEFEND_INSTRUCTION, turn_round=_flow(mtg))
        ids = [issue["id"] for issue in targets]
        listing = "\n".join(f"- {issue['id']}：{issue['problem']}；执笔者回应："
                            f"{issue.get('response') or '未采纳'}" for issue in targets)
        data = (await _reuse_or_speak(
            mtg, _step_key("rule", mtg, ids, extra=_issue_states(targets)),
            require_data=True,
            participant=_chair(mtg), kind="review_rule", turn_kind="review_rule",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 需要定夺的意见\n{listing}", name="意见清单")],
            instruction=REVIEW_RULE_INSTRUCTION, structured=_validate_rulings(ids),
            turn_round=_flow(mtg)))["data"]
        for row in data["rulings"]:
            keep = bool(row.get("keep"))
            normalized = review_rules.normalize_issue({
                "severity": row.get("severity"), "category": row.get("category"),
                "location": next((issue.get("location") for issue in targets
                                  if issue["id"] == str(row.get("id"))), ""),
                "problem": next((issue.get("problem") for issue in targets
                                 if issue["id"] == str(row.get("id"))), ""),
                "suggestion": next((issue.get("suggestion") for issue in targets
                                    if issue["id"] == str(row.get("id"))), "")})
            _update_issue(
                mtg, str(row.get("id")), standing=keep, accepted=bool(keep),
                severity=normalized["severity"], category=normalized["category"],
                disposition="主席定夺：成立" if keep else "主席定夺：否决",
                dissent=str(row.get("dissent") or "").strip())
        mtg.set_state(discussed=sorted(discussed | set(ids)))
        _patch_round(mtg, "discuss")
        return advance("verdict")

    async def _revise(self, mtg, targets: list[dict]) -> None:
        ids = [issue["id"] for issue in targets]
        listing = "\n".join(f"- {issue['id']} [{issue.get('location') or '—'}] "
                            f"{issue['problem']}；建议：{issue.get('suggestion') or '—'}"
                            for issue in targets)
        key = _step_key("revise", mtg, ids, extra=_issue_states(targets))
        result = await _reuse_or_speak(
            mtg, key,
            participant=_author(mtg), kind="author_revise", turn_kind="author_revise",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 文字级修改意见\n{listing}", name="修改意见")],
            instruction=AUTHOR_REVISE_INSTRUCTION, turn_round=_flow(mtg))
        draft = strip_outer_fence(result["content"]).strip()
        fill_key = f"{key}:fill"
        repaired = False
        spoken: list[dict] = [result]
        try:
            # 分段改写：每轮只补"这一轮还缺的节"，最多 REVISE_FILL_ROUNDS 轮（默认 2）
            for round_no in range(1, REVISE_FILL_ROUNDS + 1):
                missing = _missing_titles(draft)
                # 只有「缺章节」这一类问题时才分节补写：正文过短之类的非章节问题补章节也救不回来，
                # 直接按原样报错，免得白花一次同样限长的调用。
                if not missing or validate_artifact("proposal", draft):
                    break
                if round_no > 1:
                    # 上一轮的补丁没补全：先丢掉旧补丁再问一次，否则复用路径会把同一份残缺补丁拿回来
                    forget_turn(mtg, fill_key)
                fill = await _reuse_or_speak(
                    mtg, fill_key,
                    participant=_author(mtg), kind="author_revise",
                    turn_kind="author_revise_fill", charter=_charter(mtg),
                    segments=_fill_segments(missing, draft, round_no),
                    instruction=REVISE_FILL_INSTRUCTION, turn_round=_flow(mtg))
                spoken.append(fill)
                draft = _merge_missing_sections(
                    draft, strip_outer_fence(fill["content"]).strip(), missing)
                repaired = True
                if fill.get("truncated"):
                    # 补丁这段也被截断：它是这次没补全的直接原因，文案按它报；
                    # 硬截断说明"一次写不下"，换一轮只写仍缺的节才有意义
                    result = fill
                    continue
                # 内容性缺失（模型没写那几节）：同一件事再问一遍也不会变，交给上层重试换稿
                break
            if _revision_issues(draft, repaired=repaired):
                raise NodeFailureError(
                    _revise_failure_message(result, draft, repaired=repaired)
                    + _missing_suffix(draft))
        except NodeFailureError:
            forget_turn(mtg, key)        # 坏稿不再复用：重试要重新问模型
            forget_turn(mtg, fill_key)   # 补丁同样丢掉，否则重试拿回的还是同一份残缺补丁
            raise
        finally:
            _record_revise_usage(mtg, spoken)
        discussion = _discussion(mtg)
        clarifications = (discussion["state"].get("clarifications") or []) if discussion else []
        body = proposal.compose(draft, points=_ledger_points(mtg),
                                clarifications=clarifications)
        current = read_artifact(mtg.run_id, "proposal")
        existing = parse_front_matter(current)[1].strip() if current else ""
        if existing != body.strip():              # 重试用同一份稿：不再写出重复的一版
            write_artifact(mtg.run_id, "proposal", body, created_by="author",
                           inputs=["discussion"], status="draft")
        for issue_id in ids:
            _update_issue(mtg, issue_id, disposition="已修订，待验证", revised_round=_flow(mtg))
        store.update_meeting(mtg.meeting_id, charter_json=_charter_dict(mtg))
        mtg.reset_builder()

    async def _verify(self, mtg, targets: list[dict]) -> None:
        ids = [issue["id"] for issue in targets]
        listing = "\n".join(f"- {issue['id']} [{issue.get('location') or '—'}] "
                            f"{issue['problem']}" for issue in targets)
        version = int((latest_artifact(mtg.run_id, "proposal") or {}).get("version") or 0)
        data = (await _reuse_or_speak(
            mtg, _step_key("verify", mtg, ids, extra=f"v{version}"), require_data=True,
            participant=_chair(mtg), kind="revision_verify", turn_kind="revision_verify",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 本轮的修订意见\n{listing}", name="修订意见")],
            instruction=REVISION_VERIFY_INSTRUCTION, structured=_validate_verified(ids),
            turn_round=_flow(mtg)))["data"]
        for row in data["verified"]:
            _update_issue(mtg, str(row["id"]),
                          disposition="已修订并验证" if row.get("fixed") else "未改好")
