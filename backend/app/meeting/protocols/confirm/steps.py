"""确认协议 / 确认协议的普通步骤：不直接触碰 emit / _discussion / 角色目录。"""
from __future__ import annotations

from app.artifacts.store import latest_artifact
from app.conversation.builder import Segment
from app.meeting import confirm_rules, minutes, review_rules, store
from app.meeting.calls import speak, speak_many
from app.meeting.protocols.base import (
    advance,
    done,
)

from .constants import (
    _RANK,
    EXPECT_INSTRUCTION,
    FIDELITY_INSTRUCTION,
    INTAKE_INSTRUCTION,
    KIND_NAMES,
    MERGE_INSTRUCTION,
    QUALITY_INSTRUCTION,
)
from .state import (
    _blocking,
    _chair,
    _charter,
    _checkers,
    _closed_indexes,
    _done,
    _fidelity_table,
    _finish_step,
    _flow,
    _indexes_line,
    _items,
    _items_table,
    _ledger_points,
    _mark,
    _next_number,
    _program_items,
    _quality_reviewers,
    _quality_table,
    _spec_text,
    _where,
)
from .validators import (
    _validate_expected,
    _validate_fidelity,
    _validate_items,
    _validate_merge,
    _validate_quality,
)


class ConfirmSteps:
    """确认协议里不直接触碰 emit / _discussion / 角色目录的步骤。"""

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
            store.update_meeting(mtg.meeting_id, round=flow, phase="intake", state_json={
                **state, "reopen_feedback": "", "intake_feedback": text,
                "last_items": list(state.get("items") or []),
                "rework_pending": False,
                "verdict": None, "accepted_by_user": False,
                "summary": None, "blocking": None, "gate_disposition": None})
            mtg.reset_builder()
            return
        if state.get("rework_pending"):
            flow = _flow(mtg) + 1
            store.update_meeting(mtg.meeting_id, round=flow, phase="prepare", state_json={
                **state, "rework_pending": False, "verdict": None,
                "accepted_by_user": False,
                "summary": None, "blocking": None, "gate_disposition": None})
            mtg.reset_builder()

    async def step_intake(self, mtg):
        if _done(mtg, "intake"):
            return advance("prepare")
        text = str(mtg.state().get("intake_feedback") or "").strip()
        if not text:
            _mark(mtg, "intake")
            return advance("prepare")
        if not mtg.participants("chair"):             # 还没建过参会者：先补准备
            _mark(mtg, "intake")
            return advance("prepare")
        chair = _chair(mtg)
        found = store.find_turn(mtg.meeting_id, phase="intake", round=_flow(mtg),
                                kind="confirm_intake", speaker_id=chair["id"])
        data = found["data"] if found else (await speak(
            mtg, chair, kind="confirm_intake", turn_kind="confirm_intake",
            charter=_charter(mtg),
            segments=[Segment("append", f"## 用户的反馈\n{text}", name="反馈")],
            instruction=INTAKE_INSTRUCTION, structured=_validate_items(allow_empty=False),
            turn_round=_flow(mtg)))["data"]
        items = _items(mtg)
        number = _next_number(items, list(mtg.state().get("last_items") or []))
        # 追加前按（轮次、出处、需求、问题）签名去重：崩溃重入按已落盘的发言重跑入账时，
        # 同一批条目不会以新编号重复入账。
        signatures = {(item.get("round"), item.get("origin"),
                       item.get("requirement") or item.get("index"),
                       item.get("problem")) for item in items}
        for raw in data["items"]:
            kind = str(raw.get("kind") or "quality")
            if kind not in KIND_NAMES:
                kind = "quality"
            severity = raw.get("severity") if raw.get("severity") in _RANK else "blocker"
            requirement = str(raw.get("requirement") or "").strip()
            index = str(raw.get("index") or "").strip()
            problem = str(raw.get("problem") or "").strip()
            signature = (_flow(mtg), "user", requirement or index, problem)
            if signature in signatures:
                continue
            signatures.add(signature)
            items.append({
                "id": f"C{number}", "kind": kind,
                "requirement": requirement,
                "index": index,
                "severity": severity if kind == "quality" else "blocker",
                "problem": problem,
                "suggestion": str(raw.get("suggestion") or "").strip(),
                "origin": "user", "round": _flow(mtg)})
            number += 1
        _finish_step(mtg, "intake", items=items, intake_feedback="")
        return advance("prepare")

    async def step_expect(self, mtg):
        if _done(mtg, "expect"):
            return advance("fidelity")
        state = mtg.state()
        if state.get("mechanical"):
            return advance("merge")                   # 机械核对不过：不调模型
        if mtg.state().get("expected"):               # 写下的预期各轮沿用，不再重写
            _mark(mtg, "expect")
            return advance("fidelity")
        if not bool(mtg.params().get("expected_first", True)):
            _mark(mtg, "expect")
            return advance("fidelity")
        indexes = _closed_indexes(_ledger_points(mtg))
        if not indexes:
            _mark(mtg, "expect")
            return advance("fidelity")
        charter = _charter(mtg, include_spec=False)     # 只读账本，不看需求规格
        checkers = _checkers(mtg)
        results = await speak_many(mtg, [
            {"participant": checker, "kind": "expect", "turn_kind": "expect",
             "charter": charter, "segments": [],
             "instruction": EXPECT_INSTRUCTION + _indexes_line("覆盖", indexes),
             "structured": _validate_expected(indexes), "turn_round": _flow(mtg)}
            for checker in checkers])
        expected = dict(state.get("expected") or {})
        for checker, result in zip(checkers, results):
            expected[str(checker["id"])] = list(result["data"]["expected"])
        _finish_step(mtg, "expect", expected=expected)
        return advance("fidelity")

    async def step_fidelity(self, mtg):
        if _done(mtg, "fidelity"):
            return advance("quality")
        if mtg.state().get("mechanical"):
            return advance("merge")
        points = _ledger_points(mtg)
        coverage = str(mtg.params().get("coverage") or "full")
        checkers = _checkers(mtg)
        assignments = self._assignments(mtg, checkers, points, coverage)
        previous_added: list[str] = []
        if _flow(mtg) > 1:
            assignments = self._incremental_assignments(mtg, assignments)
            # 详设 §9.4：上一轮"凭空新增"的需求在增量轮也要重新核对——
            # 否则它结构性地漏出复核，分析没改的那条会让确认误判通过
            previous_added = sorted({str(item.get("requirement"))
                                     for item in mtg.state().get("last_items") or []
                                     if item.get("kind") == "added" and item.get("requirement")})
        active = [checker for checker in checkers if assignments.get(checker["id"])]
        if not active and not previous_added:
            _finish_step(mtg, "fidelity", fidelity=[], added=[])
            return advance("quality")
        if not active and previous_added:
            active = [checkers[0]]              # 没有决策点要核对，也要有人复查上轮的凭空新增
            assignments = {active[0]["id"]: []}
        expected = dict(mtg.state().get("expected") or {})
        charter = _charter(mtg)
        calls = []
        for checker in active:
            indexes = assignments[checker["id"]]
            own = [row for row in expected.get(str(checker["id"]), [])
                   if str(row.get("index")) in set(indexes)]
            segments = []
            if own:
                text = "\n".join(f"- {row['index']}：{row['content']}" for row in own)
                segments.append(Segment("append", "## 你写下的预期\n" + text, name="预期"))
            calls.append({
                "participant": checker, "kind": "fidelity", "turn_kind": "fidelity",
                "charter": charter, "segments": segments,
                "instruction": FIDELITY_INSTRUCTION + _indexes_line("核对", indexes)
                               + (f"\n上一轮发现这些需求凭空新增，请重新核对它们是否仍然没有账本"
                                  f"依据（需求已删除或依据已补上就不再报）："
                                  + "、".join(previous_added) if previous_added else ""),
                "structured": _validate_fidelity(indexes), "turn_round": _flow(mtg)})
        results = await speak_many(mtg, calls)
        rows: list[dict] = []
        added: list[dict] = []
        for checker, result in zip(active, results):
            data = result["data"]
            for item in data.get("checks") or []:
                rows.append({"index": str(item.get("index")), "result": item.get("result"),
                             "reason": str(item.get("reason") or ""),
                             "checker": checker["display_name"]})
            for item in data.get("added") or []:
                added.append({"requirement": str(item.get("requirement")),
                              "reason": str(item.get("reason")),
                              "checker": checker["display_name"]})
        _finish_step(mtg, "fidelity", fidelity=rows, added=added)
        return advance("quality")

    def _incremental_assignments(self, mtg,
                                 assignments: dict[int, list[str]]) -> dict[int, list[str]]:
        """第 2 轮起只看上一轮标为走样或遗漏的决策点，以及改动过的需求所引用的决策点。"""
        state = mtg.state()
        targets: set[str] = set()
        for item in state.get("last_items") or []:
            if item.get("kind") in ("distorted", "missing") and item.get("index"):
                targets.add(str(item["index"]))
        changed = set(state.get("changed") or [])
        if changed:
            for row in confirm_rules.parse_matrix(_spec_text(mtg)):
                if row["requirement"] in changed:
                    targets |= set(row["points"])
        return {pid: [index for index in indexes if index in targets]
                for pid, indexes in assignments.items()}

    async def step_quality(self, mtg):
        if _done(mtg, "quality"):
            return advance("merge")
        state = mtg.state()
        if state.get("mechanical"):
            return advance("merge")
        requirement_ids = [item["id"]
                           for item in confirm_rules.parse_requirements(_spec_text(mtg))]
        allowed = requirement_ids
        if _flow(mtg) > 1:
            marked = {item.get("requirement") for item in state.get("last_items") or []
                      if item.get("kind") == "quality" and item.get("requirement")}
            wanted = marked | set(state.get("changed") or [])
            allowed = [requirement for requirement in requirement_ids if requirement in wanted]
            if not allowed:
                _finish_step(mtg, "quality", quality_issues=[])
                return advance("merge")
        reviewers = _quality_reviewers(mtg)
        instruction = QUALITY_INSTRUCTION
        if _flow(mtg) > 1:
            instruction += "\n本轮只看这些需求：" + "、".join(allowed) + "。"
        results = await speak_many(mtg, [
            {"participant": reviewer, "kind": "quality", "turn_kind": "quality",
             "charter": _charter(mtg), "segments": [], "instruction": instruction,
             "structured": _validate_quality, "turn_round": _flow(mtg)}
            for reviewer in reviewers])
        issues: list[dict] = []
        seen: set[tuple] = set()
        for result in results:
            for raw in result["data"].get("issues") or []:
                requirement = str(raw.get("requirement") or "").strip()
                if requirement not in requirement_ids:
                    continue                          # 不是现有需求编号：不计入
                if _flow(mtg) > 1 and requirement not in allowed:
                    continue
                normalized = review_rules.normalize_issue({
                    "severity": raw.get("severity"), "category": "wording",
                    "location": requirement, "problem": raw.get("problem"),
                    "suggestion": raw.get("suggestion")})
                key = (requirement, normalized["problem"], normalized["severity"])
                if key in seen:
                    continue
                seen.add(key)
                normalized["criterion"] = str(raw.get("criterion") or "")
                issues.append(normalized)
        _finish_step(mtg, "quality", quality_issues=issues)
        return advance("merge")

    async def step_merge(self, mtg):
        if _done(mtg, "merge"):
            return advance("verdict")
        state = mtg.state()
        flow = _flow(mtg)
        intake_items = [item for item in state.get("items") or []
                        if item.get("origin") == "user"
                        and int(item.get("round") or 0) == flow]
        if flow > 1:
            # 没落到具体需求上的用户意见，程序无法判定它是否已经被处理，不能默认它已解决：
            # 上一轮的这类条目原样带到本轮（编号与内容不变，只把轮次记为本轮），
            # 清单因此非空，回流后不会变成"通过、0 条待办"；轮次用尽后走升级确认点由人决定。
            existing_ids = {item.get("id") for item in intake_items}
            intake_items.extend(
                {**item, "round": flow} for item in state.get("last_items") or []
                if item.get("origin") == "user" and not item.get("requirement")
                and item.get("id") not in existing_ids)
        program = _program_items(mtg)
        # 详设 §9.4：机械核对不过时不调模型，清单是纯程序结果，直接进入编号入账
        if program and not state.get("mechanical"):
            # 详设 §9.2：主席把各方的核对条目去重归类，走样与遗漏的还要补上落点。
            # 行首序号是去重的凭据：quality/added 条目没有决策点编号，按序号标记重复
            listing = "\n".join(f"- {position}。 [{KIND_NAMES.get(item['kind'], item['kind'])}] "
                                f"{_where(item)}：{item.get('problem') or ''}"
                                for position, item in enumerate(program, start=1))
            found = store.find_turn(mtg.meeting_id, phase="merge", round=flow,
                                    kind="confirm_merge", speaker_id=_chair(mtg)["id"])
            data = found["data"] if found else (await speak(
                mtg, _chair(mtg), kind="confirm_merge", turn_kind="confirm_merge",
                charter=_charter(mtg),
                segments=[Segment("append", f"## 待归类的核对条目\n{listing}", name="条目清单")],
                instruction=MERGE_INSTRUCTION, structured=_validate_merge(),
                turn_round=flow))["data"]
            fills: dict[str, str] = {}
            for row in data.get("items") or []:
                index = str(row.get("index") or "").strip()
                requirement = str(row.get("requirement") or "").strip()
                if index and requirement:
                    fills.setdefault(index, requirement)
            duplicates = {str(row) for row in data.get("duplicates") or []}
            for item in program:
                if item["kind"] in ("distorted", "missing") and not item["requirement"]:
                    item["requirement"] = fills.get(item["index"], "")
            # 只有质量意见与凭空新增可能被多名核对者重复报出；其余类别的序号被点名也不删
            if duplicates:
                program = [item for position, item in enumerate(program, start=1)
                           if item["kind"] not in ("quality", "added")
                           or str(position) not in duplicates]
        number = _next_number(state.get("items") or [], state.get("last_items") or [])
        # 已入账的同一批条目沿用旧编号（按轮次、出处、需求、问题签名匹配）：崩溃重入
        # 重跑汇总时不会以新编号重复入账，也不会把已入账的条目挤掉。
        existing = {(item.get("requirement") or "", item.get("index") or "",
                     item.get("problem") or ""): item
                    for item in state.get("items") or []
                    if item.get("origin") == "program" and int(item.get("round") or 0) == flow}
        merged: list[dict] = []
        for item in program:
            hit = existing.get((item.get("requirement") or "", item.get("index") or "",
                                item.get("problem") or ""))
            if hit is not None:
                merged.append(hit)
                continue
            item = {**item, "id": f"C{number}", "origin": "program", "round": flow}
            number += 1
            merged.append(item)
        _finish_step(mtg, "merge", items=list(intake_items) + merged)
        return advance("verdict")

    async def step_report(self, mtg):
        state = mtg.state()
        items = _items(mtg)
        verdict = str(state.get("verdict") or "")
        accepted_by_user = bool(state.get("accepted_by_user"))
        precheck_ok, precheck_reason = self._precheck(verdict, accepted_by_user)
        mtg.set_state(precheck_ok=precheck_ok, precheck_reason=precheck_reason)
        report = self._write_report(mtg, items, verdict, accepted_by_user)
        line = str(mtg.params().get("min_blocking_severity") or "major")
        blocking = _blocking(items, line)
        summary = (f"需求确认会议完成：结论 {'通过' if verdict == 'pass' else '不通过'}，"
                   f"{len(items)} 条待办，{len(blocking)} 条阻塞")
        # 纪要接口按会议记下的版本取；摘要与阻塞数留给 /runs/{id}/review 与指标按报告取
        mtg.set_state(minutes_version=report["version"], summary=summary, blocking=len(blocking))
        return done(summary, verdict=verdict, precheck_ok=precheck_ok,
                    precheck_reason=precheck_reason, accepted_by_user=accepted_by_user,
                    report=report, items=len(items), blocking=len(blocking))

    def _precheck(self, verdict: str, accepted_by_user: bool) -> tuple[bool, str]:
        if verdict == "pass" or accepted_by_user:
            return True, ""
        return False, "需求确认不通过，需求分析师需要按清单修改"

    def _write_report(self, mtg, items: list[dict], verdict: str,
                      accepted_by_user: bool) -> dict:
        state = mtg.state()
        latest = latest_artifact(mtg.run_id, "requirement") or {}
        mechanical = list(state.get("mechanical") or [])
        fidelity = list(state.get("fidelity") or [])
        quality = list(state.get("quality_issues") or [])
        conclusion = [f"结论：{'通过' if verdict == 'pass' else '不通过'}。"]
        if accepted_by_user:
            conclusion.append("人在回流轮次用尽的确认点上接受了现状。")
        sections = [
            ("程序核对结果", "\n".join(f"- {finding}" for finding in mechanical) or "全部通过"),
            ("逐决策点的忠实性结论", _fidelity_table(fidelity)),
            ("质量评审意见", _quality_table(quality)),
            ("结论", "\n".join(conclusion)),
            ("核对清单", _items_table(items)),
        ]
        return minutes.write_minutes(
            mtg.run_id, kind="review", created_by="chair", inputs=["requirement"],
            meeting=mtg.meeting(), participants=mtg.participants(),
            points=_ledger_points(mtg), turns=store.list_turns(mtg.meeting_id, limit=100_000),
            extra_sections=sections, meta={"review_type": "requirement"})
