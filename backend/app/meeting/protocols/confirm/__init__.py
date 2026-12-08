"""需求确认协议（详设 §9）。

步骤依次是：
  intake    受理：用户在需求确认确认点上驳回时，把意见整理成核对清单里的条目
  prepare   准备：建参会者、跑机械核对、把当前需求正文存进状态、写章程
  expect    写预期：核对者只读账本，逐个已了结的决策点写下"需求里必须出现什么"
  fidelity  忠实性核对：对照需求规格，逐个决策点给出忠实、走样或遗漏
  quality   质量评审：按需求质量特性逐项检查，问题定位到需求编号
  merge     汇总：程序把三处发现整理成清单，主席补全走样与遗漏落在哪条需求上
  verdict   裁决：程序按清单得出结论；不通过时定点回流需求分析师
  report    写确认报告（评审工件的新版本）

引擎掌控流程：机械核对不过就不调模型、清单由程序生成、结论由程序得出；
模型只负责写预期、核对、评审与归类。全部开新上下文，依据是决策点账本。"""
# ruff: noqa: F401
from __future__ import annotations

from collections.abc import Callable

from app.artifacts.store import latest_artifact, parse_front_matter, read_artifact
from app.conversation.builder import Segment
from app.engine.events import emit
from app.engine.runners import NodeFailureError
from app.engine.templates import role_library, role_suits_meeting, role_template
from app.meeting import confirm_rules, minutes, render, review_rules, store
from app.meeting.calls import meeting_input_budget, speak, speak_many
from app.meeting.protocols.base import (
    MeetingProtocol,
    advance,
    done,
    register_protocol,
    reroute_or_escalate,
)

from .constants import (
    _FAIL_KINDS,
    _QUALITY_CRITERIA,
    _RANK,
    EXPECT_INSTRUCTION,
    FIDELITY_INSTRUCTION,
    INTAKE_INSTRUCTION,
    KIND_NAMES,
    MERGE_INSTRUCTION,
    MODE_NAMES,
    QUALITY_INSTRUCTION,
    RESULT_NAMES,
    Validator,
)
from .state import (
    _blocking,
    _cell,
    _chair,
    _charter,
    _charter_dict,
    _checkers,
    _closed_indexes,
    _dedupe,
    _discussion,
    _done,
    _fidelity_table,
    _finish_step,
    _flow,
    _indexes_line,
    _items,
    _items_table,
    _items_text,
    _last_items_text,
    _ledger_points,
    _mark,
    _next_number,
    _program_items,
    _quality_reviewers,
    _quality_table,
    _review_meeting,
    _spec_bodies,
    _spec_text,
    _where,
)
from .steps import ConfirmSteps
from .validators import (
    _validate_expected,
    _validate_fidelity,
    _validate_items,
    _validate_merge,
    _validate_quality,
)


# ---------------- 协议 ----------------
@register_protocol
class ConfirmProtocol(ConfirmSteps, MeetingProtocol):
    name = "confirm"
    steps = ("intake", "prepare", "expect", "fidelity", "quality", "merge", "verdict",
             "report")

    async def step_prepare(self, mtg):
        if _done(mtg, "prepare"):
            state = mtg.state()
            return advance("merge" if state.get("mechanical") else "expect")
        if not read_artifact(mtg.run_id, "requirement"):
            raise NodeFailureError("需求确认会议需要需求规格工件，但规格还没有产出", fatal=True)
        self._ensure_participants(mtg)
        state = mtg.state()
        flow = _flow(mtg)
        text = _spec_text(mtg)
        points = _ledger_points(mtg)
        bodies = _spec_bodies(text)
        changes: dict = {
            "mechanical": confirm_rules.mechanical_check(text, points),
            "spec": bodies,
            # 每一轮的三处核对结果全量重来，上一轮的不带进本轮
            "fidelity": [], "added": [], "quality_issues": [],
        }
        if flow > 1:
            previous = dict(state.get("spec") or {})
            changes["changed"] = confirm_rules.changed_requirements(previous, bodies)
            changes["last_spec"] = previous
        mtg.set_state(**changes)
        store.update_meeting(mtg.meeting_id, charter_json=_charter_dict(mtg))
        mtg.reset_builder()
        # 先记完成标记再发事件：事件发送处被杀时重入不会重复发同一轮的轮次事件
        # （事件本身可能丢失，与已登记的裁决事件抑制窗口同族）
        _mark(mtg, "prepare")
        await emit(mtg.run_id, "review_round_started", mtg.node_id, {
            "meeting_id": mtg.meeting_id, "round": flow, "protocol": "confirm",
            "incremental": flow > 1, "rounds_max": mtg.max_rounds()})
        return advance("merge" if changes["mechanical"] else "expect")

    def _ensure_participants(self, mtg) -> None:
        existing = {(row["mode"], row["role_key"], row["display_name"])
                    for row in mtg.participants()}

        def add(row: dict, mode: str) -> None:
            key = (mode, row.get("role_key"), row["display_name"])
            if key in existing:
                return
            store.add_participant(
                mtg.meeting_id, role_key=row.get("role_key"),
                display_name=row["display_name"], mode=mode,
                system_prompt=row.get("system_prompt") or "",
                model_id=row.get("model_id"), source="template")
            existing.add(key)

        if not mtg.participants("chair"):
            template = role_template("review_chair")
            if template is None:
                raise NodeFailureError("角色库里没有评审主席（review_chair）", fatal=True)
            add({"role_key": "review_chair", "display_name": template["name"],
                 "system_prompt": template["system_prompt"], "model_id": None}, "chair")

        discussion = _discussion(mtg)
        if discussion is None:
            raise NodeFailureError("需求确认会议缺少讨论会议，无法取得核对者与账本", fatal=True)
        base = store.list_participants(discussion["id"])
        for row in base:
            if row["mode"] in ("participant", "proxy"):
                add(row, "checker")
        if not mtg.participants("checker"):
            raise NodeFailureError("讨论会议没有可用的核对者，无法进行需求确认", fatal=True)
        for row in self._quality_sources(mtg, base):
            add(row, "quality_reviewer")
        if not mtg.participants("quality_reviewer"):
            raise NodeFailureError("需求确认会议缺少质量评审者，无法继续", fatal=True)

    def _quality_sources(self, mtg, base: list[dict]) -> list[dict]:
        """质量评审者取评审会议的评审者各行；没有评审会议时按评审协议的名单规则取
        （reviewers_max、reviewers_min 与固定人数与评审协议同一口径）。"""
        review = _review_meeting(mtg)
        if review is not None:
            reviewers = [row for row in store.list_participants(review["id"])
                         if row["mode"] == "reviewer"]
            if reviewers:
                return reviewers
        library = {row["role_key"]: row for row in role_library()}
        spec = (mtg.run_config().get("rosters") or {}).get("reviewers") or {}
        configured = [str(key) for key in (spec.get("role_keys") or [])]
        count = int(spec.get("count") or 0)
        limit = int(mtg.params().get("reviewers_max") or 0)   # 0 表示不限制
        if configured:
            problems = [f"已不存在：{key}" for key in configured if key not in library]
            problems += [f"不适合参加评审会议：{key}" for key in configured
                         if key in library and not role_suits_meeting(library[key], "review")]
            if problems:
                raise NodeFailureError("运行级配置点名的评审角色有问题：" + "；".join(problems)
                                  + "，请修改运行级配置", fatal=True)
            reviewers = [{"role_key": key, "display_name": library[key]["name"],
                          "system_prompt": library[key]["system_prompt"], "model_id": None}
                         for key in configured]
        else:
            reviewers = [row for row in base if row["mode"] == "participant"]
            if not reviewers:
                suitable = [row for row in library.values()
                            if "review" in ((row.get("meta") or {}).get("meeting_roles") or [])]
                reviewers = [{"role_key": row["role_key"], "display_name": row["name"],
                              "system_prompt": row["system_prompt"], "model_id": None}
                             for row in suitable[:3]]
        if count:
            reviewers = reviewers[:count]
        if limit:
            reviewers = reviewers[:limit]
        minimum = int(mtg.params().get("reviewers_min") or 0)
        if len(reviewers) < max(1, minimum):
            raise NodeFailureError(f"评审者人数不足：需要至少 {max(1, minimum)} 名，"
                              f"当前只有 {len(reviewers)} 名", fatal=True)
        return reviewers

    def _assignments(self, mtg, checkers: list[dict], points: list[dict],
                     coverage: str) -> dict[int, list[str]]:
        """每个核对者本轮要核对的决策点。

        full 是全部已了结的决策点；partitioned 是它在讨论会议的账本里表过态的那些，
        需求方代理仍然核对全部（确认会议的参会者是讨论会议那几行的副本，按角色键对应回去）。
        """
        closed = _closed_indexes(points)
        if coverage != "partitioned":
            return {checker["id"]: list(closed) for checker in checkers}
        discussion = _discussion(mtg)
        base = store.list_participants(discussion["id"]) if discussion else []
        assignments: dict[int, list[str]] = {}
        for checker in checkers:
            source = next((row for row in base
                           if row["role_key"] == checker["role_key"]
                           and row["display_name"] == checker["display_name"]), None)
            if source is None:
                # 对应不回去（临时角色等）：按全员核对处理，宁可多查也不漏查
                assignments[checker["id"]] = list(closed)
                continue
            if source["mode"] == "proxy":
                assignments[checker["id"]] = list(closed)
                continue
            assignments[checker["id"]] = [
                point["index"] for point in points
                if point["index"] in closed
                and str(source["id"]) in (point.get("stances") or {})]
        return assignments

    async def step_verdict(self, mtg):
        if _done(mtg, "verdict"):
            return advance("report")
        line = str(mtg.params().get("min_blocking_severity") or "major")
        items = _items(mtg)
        verdict = confirm_rules.confirm_verdict(items, blocking_line=line)
        already = int(mtg.state().get("verdict_round") or 0) == _flow(mtg)
        mtg.set_state(verdict=verdict, verdict_round=_flow(mtg))
        if not already:                               # 升级确认点恢复时不再重复发事件
            await emit(mtg.run_id, "review_verdict", mtg.node_id, {
                "meeting_id": mtg.meeting_id, "round": _flow(mtg), "protocol": "confirm",
                "verdict": verdict, "blocking": len(_blocking(items, line)),
                "issues": len(items)})
        if verdict == "pass":
            _mark(mtg, "verdict")
            return advance("report")
        feedback = "需求确认不通过，请按清单逐条修改：\n" + _items_text(items)
        result = await reroute_or_escalate(
            mtg, ["requirement"], feedback,
            title="需求确认不通过", description=feedback[:3000],
            summary="需求确认结论：不通过，回流需求分析师")
        if result is None:                            # 人在确认点上接受现状
            mtg.set_state(accepted_by_user=True)
            _mark(mtg, "verdict")
            return advance("report")
        if result.action == "suspend":                # 回流轮次用尽：等人决定，决定前不推进
            return result
        # 回流标记（rework_pending/awaiting_rework）由编排器在接受回流之后写进会议状态：
        # 这里提前写的话，进程在编排器接受之前中断，重入会加一轮去等一场没有发起的返工。
        # 裁决这步也不记完成标记：重入时从本步重跑，程序重新裁决并再次发出回流指令。
        mtg.set_state(last_items=items)
        return result
