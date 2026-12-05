"""ReviewSteps：review 协议里不调 speak 的步骤（与 __init__ 里的步骤同属一个类）。"""


from app.artifacts.store import latest_artifact
from app.conversation.builder import Segment
from app.engine.events import emit
from app.engine.runners import NodeFailureError
from app.engine.templates import role_library, role_suits_meeting, role_template
from app.meeting import minutes, review_rules, store
from app.meeting.calls import speak_many
from app.meeting.protocols.base import advance, done, reroute_or_escalate
from app.meeting.seats import record_seat_degrade, resolve_seat

from .constants import (
    MODE_NAMES,
    REVIEW_DELTA_INSTRUCTION,
    REVIEW_INSTRUCTION,
    REVIEW_POINTS_INSTRUCTION,
    REVIEW_WITH_POINTS_INSTRUCTION,
)
from .state import (
    _charter,
    _charter_dict,
    _discussion,
    _done,
    _fill_reviewers,
    _finish_step,
    _flow,
    _idea_segments,
    _issues,
    _ledger_points,
    _ledger_snapshot,
    _patch_round,
    _reviewers,
    _round_issues,
    _targets,
    _update_issue,
)
from .validators import _validate_focus, _validate_review


class ReviewSteps:
    async def on_enter(self, mtg) -> None:
        state = mtg.state()
        mtg.consume_feedback()
        state = mtg.state()
        text = str(state.get("reopen_feedback") or "").strip()
        if text and not state.get("intake_feedback"):
            flow = _flow(mtg) + 1
            speaker = ("评审意见" if state.get("feedback_kind") in ("reroute", "reroute_self")
                       else "用户")
            # 断点保护：反馈发言已经落盘就不再重复写（按轮次与内容去重，复议分支的记法）
            existing = {turn["content"] for turn in store.round_turns(
                mtg.meeting_id, round=flow, kinds=["user_feedback"])}
            if text not in existing:
                store.add_turn(mtg.meeting_id, round=flow, phase="intake", speaker_id=None,
                               speaker_name=speaker, kind="user_feedback", content=text)
            # 轮次、反馈的移交与滞留标记、旧报告字段、旧处置记录的清理一次写完：中途崩溃不会重复加轮
            # 章程一并刷新：纪要头部的"会议信息"与插话回应不再读到上一轮的旧方案文本
            store.update_meeting(mtg.meeting_id, round=flow, phase="intake",
                                 charter_json=_charter_dict(mtg), state_json={
                **state, "reopen_feedback": "", "intake_feedback": text,
                "rework_pending": False,
                "verdict": None, "accepted_by_user": False,
                "summary": None, "blocking": None, "gate_disposition": None,
                "unfixed": [], "discussed": [], "verify_retry_done": False,
                "review_batch": []})
            mtg.reset_builder()
            return
        if state.get("rework_pending"):
            flow = _flow(mtg) + 1
            store.update_meeting(mtg.meeting_id, round=flow, phase="prepare", state_json={
                **state, "rework_pending": False,
                "verdict": None, "accepted_by_user": False, "summary": None, "blocking": None,
                "gate_disposition": None, "intake_to": None,
                "unfixed": [], "discussed": [], "verify_retry_done": False,
                "review_batch": []})
            mtg.reset_builder()


    async def _ensure_participants(self, mtg) -> None:
        """建主席、作者、评审者与需求方代理。

        评审者默认走席位降级链（`app.meeting.seats.resolve_seat`）：点名的角色能用就用，
        不能继承讨论会的名册、再从角色库补齐、最后请主持人兼任；**人数不足不再让整个节点
        fatal**，只有连一个人都凑不出来才报错。每次降级都落一条自动决策留痕。
        """
        library = {row["role_key"]: row for row in role_library()}
        discussion = _discussion(mtg)
        base = store.list_participants(discussion["id"]) if discussion else []
        desired: list[dict] = []

        # 讨论会议没有主席这一行（它的参会者是主持人、参会者与需求方代理），
        # 评审主席一律取角色库的模板，不从讨论会议继承。
        template = role_template("review_chair")
        desired.append({"role_key": "review_chair", "display_name": template["name"],
                        "mode": "chair", "system_prompt": template["system_prompt"],
                        "model_id": None})
        author = next((row for row in base if row["mode"] == "facilitator"), None)
        if author is not None:
            desired.append({"role_key": author["role_key"],
                            "display_name": author["display_name"], "mode": "author",
                            "system_prompt": author["system_prompt"],
                            "model_id": author["model_id"]})
        else:
            template = role_template("facilitator")
            desired.append({"role_key": "facilitator", "display_name": template["name"],
                            "mode": "author", "system_prompt": template["system_prompt"],
                            "model_id": None})

        spec = (mtg.run_config().get("rosters") or {}).get("reviewers") or {}
        configured = [str(key) for key in (spec.get("role_keys") or [])]
        if configured:
            problems = [f"已不存在：{key}" for key in configured if key not in library]
            problems += [f"不适合参加评审会议：{key}" for key in configured
                         if key in library and not role_suits_meeting(library[key], "review")]
            if problems:
                raise NodeFailureError("运行级配置点名的评审角色有问题：" + "；".join(problems)
                                  + "，请修改运行级配置", fatal=True)
            reviewers = [{"role_key": key, "display_name": library[key]["name"], "mode": "reviewer",
                          "system_prompt": library[key]["system_prompt"], "model_id": None}
                         for key in configured]
        else:
            reviewers = [{"role_key": row["role_key"], "display_name": row["display_name"],
                          "mode": "reviewer", "system_prompt": row["system_prompt"],
                          "model_id": row["model_id"]}
                         for row in base if row["mode"] == "participant"]
        limit = int(mtg.params().get("reviewers_max") or 0)     # 0 表示不限制
        count = int(spec.get("count") or 0)                     # 运行级配置的固定人数
        if count:
            reviewers = reviewers[:count]
        if limit:
            reviewers = reviewers[:limit]
        if not reviewers:
            suitable = [row for row in library.values()
                        if "review" in ((row.get("meta") or {}).get("meeting_roles") or [])]
            reviewers = [{"role_key": row["role_key"], "display_name": row["name"],
                          "mode": "reviewer", "system_prompt": row["system_prompt"],
                          "model_id": None} for row in suitable[:3]]
            if count:
                reviewers = reviewers[:count]
        minimum = max(1, int(mtg.params().get("reviewers_min") or 0))
        if len(reviewers) < minimum:
            # 讨论班底常常只有一两位（比如只点了架构师），直接报「人数不足」会让人
            # 一头雾水：这里先从角色库补足，凑不齐才报错。
            reviewers = _fill_reviewers(library, reviewers,
                                        taken={row["role_key"] for row in desired},
                                        limit=limit, minimum=minimum)
            if count:
                reviewers = reviewers[:count]
        if len(reviewers) < minimum:
            raise NodeFailureError(
                f"评审者人数不足：需要至少 {minimum} 名，当前只有 {len(reviewers)} 名。"
                f"要么在讨论会里多添一位能评审的组员，要么到「角色」页给工程角色勾上「评审」，"
                f"要么把这次运行的评审人数下限降到 {max(1, len(reviewers))}。", fatal=True)
        desired += reviewers[:limit or None]

        proxy = next((row for row in base if row["mode"] == "proxy"), None)
        if proxy is not None:
            desired.append({"role_key": proxy["role_key"], "display_name": proxy["display_name"],
                            "mode": "proxy", "system_prompt": proxy["system_prompt"],
                            "model_id": proxy["model_id"]})

        existing = {(row["mode"], row["role_key"], row["display_name"])
                    for row in mtg.participants()}
        for row in desired:
            key = (row["mode"], row["role_key"], row["display_name"])
            if key in existing:
                continue
            store.add_participant(
                mtg.meeting_id, role_key=row["role_key"], display_name=row["display_name"],
                mode=row["mode"], system_prompt=row["system_prompt"],
                model_id=row["model_id"], source="template")

    # ---------- 先写要点、独立评审 ----------
    async def step_points(self, mtg):
        if _done(mtg, "points"):
            return advance("review")
        if not bool(mtg.params().get("pre_brief", True)):
            _patch_round(mtg, "points")
            return advance("review")
        charter = _charter(mtg, include_proposal=False)
        context = _idea_segments(mtg)
        await speak_many(mtg, [
            {"participant": reviewer, "kind": "review_points", "turn_kind": "review_points",
             "charter": charter, "segments": context, "instruction": REVIEW_POINTS_INSTRUCTION,
             "structured": _validate_focus, "turn_round": _flow(mtg)}
            for reviewer in _reviewers(mtg)])
        _patch_round(mtg, "points")
        return advance("review")

    async def step_review(self, mtg):
        if _done(mtg, "review"):
            return advance("merge")
        incremental = _flow(mtg) > 1
        kind = "review_delta" if incremental else "review"
        structured = (lambda data: _validate_review(data, delta=True)) if incremental \
            else _validate_review
        charter = _charter(mtg)
        segments = ([Segment("append", "## 上一轮的决策级意见\n" + "\n".join(
            f"- {issue['id']} [{issue.get('location') or '—'}] {issue.get('problem')}；"
            f"处置：{issue.get('disposition') or '—'}"
            for issue in _round_issues(mtg) if issue.get("category") == "decision"), name="上一轮意见")]
            if incremental else [])
        # 详设 §8.2：独立评审对照方案与自己写的要点——把每名评审者在要点步写下的内容并进它的上下文
        own_points: dict[int, Segment] = {}
        if not incremental:
            for reviewer in _reviewers(mtg):
                found = store.find_turn(mtg.meeting_id, phase="points", round=_flow(mtg),
                                        kind="review_points", speaker_id=reviewer["id"])
                if found:
                    own_points[reviewer["id"]] = Segment(
                        "append", f"## 你写下的评审要点\n{found['content']}", name="评审要点")
        results = await speak_many(mtg, [
            {"participant": reviewer, "kind": kind, "turn_kind": kind,
             "charter": charter,
             "segments": ([*segments, own_points[reviewer["id"]]]
                          if reviewer["id"] in own_points else segments),
             "instruction": (REVIEW_WITH_POINTS_INSTRUCTION
                             if reviewer["id"] in own_points
                             else (REVIEW_DELTA_INSTRUCTION if incremental
                                   else REVIEW_INSTRUCTION)),
             "structured": structured, "turn_round": _flow(mtg)}
            for reviewer in _reviewers(mtg)])
        strengths = dict(mtg.state().get("strengths") or {})
        batch = list(mtg.state().get("review_batch") or [])
        for reviewer, result in zip(_reviewers(mtg), results, strict=False):
            data = result["data"]
            if data.get("strengths"):
                strengths[reviewer["display_name"]] = (
                    list(strengths.get(reviewer["display_name"]) or [])
                    + list(data["strengths"]))
            for raw in data.get("issues") or []:
                batch.append({**raw, "raised_by": [reviewer["display_name"]],
                              "origin": "reviewer"})
            for row in data.get("resolved") or []:
                issue_id = str(row.get("id"))
                handled = bool(row.get("handled"))
                note = str(row.get("note") or "").strip()
                _update_issue(mtg, issue_id, standing=not handled,
                              disposition="已处理" + (f"：{note}" if note else "")
                              if handled else "未处理")
        _finish_step(mtg, "review", strengths=strengths, review_batch=batch)
        return advance("merge")


    async def step_verdict(self, mtg):
        if _done(mtg, "verdict"):
            return advance("revise")
        line = str(mtg.params().get("min_blocking_severity") or "major")
        issues = _issues(mtg)
        verdict = review_rules.verdict(issues, blocking_line=line)
        blocking = review_rules.blocking(issues, line=line)
        already = int(mtg.state().get("verdict_round") or 0) == _flow(mtg)
        mtg.set_state(verdict=verdict, verdict_round=_flow(mtg))
        if not already:                               # 升级确认点恢复时不再重复发事件
            await emit(mtg.run_id, "review_verdict", mtg.node_id, {
                "meeting_id": mtg.meeting_id, "round": _flow(mtg), "verdict": verdict,
                "blocking": len(blocking), "issues": len(issues)})
        if verdict != "return":
            _patch_round(mtg, "verdict")
            return advance("revise")
        feedback = ("评审会议要求复议以下决策级问题：\n"
                    + review_rules.feedback_text(issues, blocking_line=line))
        result = await reroute_or_escalate(
            mtg, ["discuss"], feedback,
            title="评审意见仍为阻塞", description=feedback[:3000],
            summary="评审结论：退回讨论会议复议",
            extra_payload=({"family_hint": mtg.state()["family_hint"]}
                           if mtg.state().get("family_hint") else None))
        if result is None:                            # 人在确认点上接受现状
            mtg.set_state(accepted_by_user=True)
            _patch_round(mtg, "verdict")
            return advance("revise")
        if result.action == "suspend":                # 回流轮次用尽：等人决定，决定前不推进
            return result
        # 回流标记（rework_pending/awaiting_rework）由编排器在接受回流之后写进会议状态：
        # 这里提前写的话，进程在编排器接受之前中断，重入会加一轮去等一场没有发起的返工。
        # 裁决这步也不记完成标记：重入时从本步重跑，程序重新裁决并再次发出回流指令。
        mtg.set_state(ledger_snapshot=_ledger_snapshot(mtg))
        return result

    async def step_revise(self, mtg):
        if _done(mtg, "revise"):
            return advance("verify")
        # 走到这里时结论不会是"退回且人未接受"：退回在裁决步就发起了回流，
        # 评审这里不修订；人在确认点上接受现状时会把 accepted_by_user 置真。
        targets = _targets(mtg, lambda issue: issue.get("standing", True)
                           and issue.get("accepted") is True
                           and issue.get("category") == "wording"
                           and issue.get("disposition") not in ("已修订并验证", "已修订，待验证"))
        if not targets:
            _patch_round(mtg, "revise")
            return advance("verify")
        await self._revise(mtg, targets)
        _patch_round(mtg, "revise")
        return advance("verify")

    async def step_verify(self, mtg):
        if _done(mtg, "verify"):
            return advance("report")
        pending = _targets(mtg, lambda issue: issue.get("disposition") == "已修订，待验证")
        if not pending:
            pending = _targets(mtg, lambda issue: issue.get("disposition") == "未改好")
            if not pending or mtg.state().get("verify_retry_done"):
                _patch_round(mtg, "verify")
                return advance("report")
        await self._verify(mtg, pending)
        remaining = _targets(mtg, lambda issue: issue.get("disposition") == "未改好")
        if remaining and not mtg.state().get("verify_retry_done"):
            await self._revise(mtg, remaining)        # 只对没改好的再修订一次
            await self._verify(mtg, remaining)
            remaining = _targets(mtg, lambda issue: issue.get("disposition") == "未改好")
            mtg.set_state(verify_retry_done=True)
        if remaining:
            mtg.set_state(unfixed=[issue["id"] for issue in remaining])
        _patch_round(mtg, "verify")
        return advance("report")

    # ---------- 报告 ----------
    async def step_report(self, mtg):
        issues = _issues(mtg)
        verdict = str(mtg.state().get("verdict") or "")
        accepted_by_user = bool(mtg.state().get("accepted_by_user"))
        unfixed = list(mtg.state().get("unfixed") or [])
        precheck_ok, precheck_reason = self._precheck(verdict, accepted_by_user, unfixed)
        mtg.set_state(precheck_ok=precheck_ok, precheck_reason=precheck_reason)
        report = self._write_report(mtg, issues, verdict, accepted_by_user, unfixed)
        blocking = review_rules.blocking(
            issues, line=str(mtg.params().get("min_blocking_severity") or "major"))
        summary = (f"评审会议完成：结论 {review_rules.VERDICT_NAMES.get(verdict, verdict)}，"
                   f"{len(issues)} 条意见，{len(blocking)} 条达到阻塞线")
        # 纪要接口按会议记下的版本取；摘要与阻塞数留给 /runs/{id}/review 与指标按报告取
        mtg.set_state(minutes_version=report["version"], summary=summary, blocking=len(blocking))
        return done(summary, verdict=verdict, precheck_ok=precheck_ok,
                    precheck_reason=precheck_reason, accepted_by_user=accepted_by_user,
                    report=report, issues=len(issues), blocking=len(blocking))

    def _precheck(self, verdict: str, accepted_by_user: bool,
                  unfixed: list[str]) -> tuple[bool, str]:
        if unfixed:
            return False, "有意见没有改好：" + "、".join(unfixed)
        if verdict == "return" and not accepted_by_user:
            return False, "评审结论为退回，讨论会议需要先复议"
        return True, ""

    def _write_report(self, mtg, issues: list[dict], verdict: str,
                      accepted_by_user: bool, unfixed: list[str]) -> dict:
        latest = latest_artifact(mtg.run_id, "proposal") or {}
        strengths = []
        for rows in (mtg.state().get("strengths") or {}).values():
            strengths += [f"- {item}" for item in rows]
        conclusion = [f"结论：{review_rules.VERDICT_NAMES.get(verdict, verdict)}。"]
        if accepted_by_user:
            conclusion.append("人在回流轮次用尽的确认点上接受了现状。")
        if unfixed:
            conclusion.append("有意见没有改好：" + "、".join(unfixed) + "。")
        dissent = [f"- {issue['id']}：{issue['dissent']}" for issue in issues
                   if issue.get("dissent")]
        sections = [
            ("评了什么", f"- 建设方案 v{latest.get('version', '?')}；评审 {_flow(mtg)} 轮"),
            ("谁评的", "\n".join(f"- {row['display_name']}（{MODE_NAMES.get(row['mode'], row['mode'])}）"
                                for row in mtg.participants()) or "（无）"),
            ("结论", "\n".join(conclusion)),
            ("问题清单及处置状态", "\n".join(review_rules.issue_lines(issues))),
            ("优点", "\n".join(strengths) or "（无）"),
            ("保留的异议", "\n".join(dissent) or "（无）"),
        ]
        return minutes.write_minutes(
            mtg.run_id, kind="review", created_by="chair", inputs=["proposal"],
            meeting=mtg.meeting(), participants=mtg.participants(),
            points=_ledger_points(mtg), turns=store.list_turns(mtg.meeting_id, limit=100_000),
            extra_sections=sections, meta={"review_type": "proposal"})
