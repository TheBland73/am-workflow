"""四类评审面板与工程审计。"""

from __future__ import annotations

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .calls import (
    _call_review,
)
from .codescan import (
    _audit_state,
    _ids_in,
    _workspace_hits,
)
from .issue_normalize import (
    _SCORE_PENALTY,
    _SEVERITY_CN,
    _SEVERITY_ORDER,
    _by_severity,
    _clamp,
    _fail,
    _is_actionable,
    _targets_of,
    _text,
    _unique,
)
from .tasks import (
    _task_cases,
)

_FOCUS_CRITIC = (
    "以 rubric 批判视角评审：每条结论必须指到文件、章节或任务号；"
    "给不出可执行落点的意见降级为 minor，不要用它拦流程。"
)

_FOCUS_JUNIOR = (
    "只做用例判定：主路径与边界用例过没过；失败必须给出可复现的输入/命令/期望，"
    "不要猜测实现意图，也不要给架构级建议。"
)

_FOCUS_SENIOR = (
    "只找初级 QA 找不到的风险：并发、边界、失败恢复、数据一致性、可观测性；"
    "必须给出风险排序（哪里最可能先坏），零风险的结论视为未评审。"
)

_FOCUS_SQA = (
    "软件质量视角：可维护性、可测试性、契约稳定性、文档与流程一致性；"
    "评分必须落到具体证据（文件/章节/用例），评分与阻断项分开给。"
)

_FOCUS_MEETING = (
    "评审会：每个视角给一句结论与关键意见，最后产出可执行行动项"
    "（谁、做什么、怎么算完成）；没有行动项的会等于没开。"
)

async def critic_handler(rc: RoleContext) -> RoleResult:
    """批判评审（rubric）：结论 + 分级问题 + 可执行建议。

    - 调 ``_run_review`` 拿到问题清单；
    - ``blocker`` 的 ``suggestion`` 为空或不可执行（不含文件/章节/任务号）→ 降级为 minor，
      计入 ``details["downgraded"]``——"我觉得不行"不能拦流程；
    - 仍有 blocker → block 并指向对应任务；否则 pass。
    """
    data, issues, error = await _call_review(
        rc, focus=_FOCUS_CRITIC,
        rubric=rc.cfg("rubric", ""), target_artifact=rc.cfg("target_artifact", ""),
    )
    if error:
        return _fail(f"批判评审未完成：{error}", details={"error": error})

    downgraded: list[dict] = []
    kept: list[dict] = []
    for issue in issues:
        if issue["severity"] == "blocker" and not _is_actionable(issue["suggestion"]):
            downgraded.append({
                "task_uid": issue["task_uid"], "file": issue["file"],
                "message": issue["message"],
                "reason": "建议为空或没有可执行落点（文件/章节/任务号）",
            })
            kept.append({**issue, "severity": "minor", "downgraded_from": "blocker"})
        else:
            kept.append(issue)

    counts = _by_severity(kept)
    blockers = [issue for issue in kept if issue["severity"] == "blocker"]
    targets = _targets_of(kept, ("blocker",))
    verdict = "block" if blockers else "pass"
    summary = (
        f"批判评审{'阻塞' if blockers else '通过'}：{len(kept)} 条问题（阻塞 {counts['blocker']}"
        f" / 重要 {counts['major']} / 次要 {counts['minor']}），降级 {len(downgraded)} 条"
    )
    if downgraded:
        await rc.emit("node_log", {
            "level": "warn",
            "message": f"critic 把 {len(downgraded)} 条不可执行的 blocker 降级为 minor",
            "downgraded": [item["message"][:120] for item in downgraded[:5]],
        })

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(blockers),
        targets=targets,
        evidences={
            "verdict": verdict,
            "summary": _text((data or {}).get("summary"), 1500),
            "issues": kept,
            "blocking": len(blockers),
            "downgraded": downgraded,
        },
        metrics={
            "issues": float(len(kept)),
            "blocking": float(len(blockers)),
            "downgraded": float(len(downgraded)),
        },
        details={
            "downgraded": len(downgraded),
            "downgraded_items": downgraded,
            "by_severity": counts,
        },
    )

async def jqa_audit_handler(rc: RoleContext) -> RoleResult:
    """JQA 审计（ac，不调模型）：把"声明的完成"与"证据显示的完成"逐条对齐。

    每条任务查三件事：①是否 ``status == "done"``；②``test_cases_json`` 的编号是否出现在
    ``test`` 工件里、或工作区有同名/同号的测试文件；③是否声明了 ``design_section``。
    三态落一张 ``audit_table``；``无证据`` 有任何一条 → fail（假完成嫌疑）。
    """
    tasks = list(rc.tasks)
    if not tasks:
        return _fail("没有可审计的任务：空任务集的审计等于没审", evidences={"audit_table": []})

    test_text = support.artifact_text(rc.run_id, "test")
    test_ids = _ids_in(test_text)
    rows: list[dict] = []
    counts = {"有证据": 0, "证据不足": 0, "无证据": 0}
    fake_done: list[str] = []
    unreferenced: list[str] = []
    missing_design: list[str] = []

    for task in tasks:
        uid = str(task.get("task_uid") or "")
        cases = _task_cases(task)
        case_ids = _unique([ident for case in cases for ident in _ids_in(case)])
        matched = [ident for ident in case_ids if ident in test_ids]
        # 编号归一化会吃掉分隔符，原文匹配再兜一层，避免 "TC-03" 对不上 "TC03"。
        for case in cases:
            if case and case in test_text and case not in matched:
                matched.append(case)
        file_hits = _workspace_hits(rc.run_id, [uid, *case_ids, uid.replace("_", "-")])
        has_design = bool(str(task.get("design_section") or "").strip())
        state, reason = _audit_state(
            task, has_ref=bool(matched), has_file=bool(file_hits), has_design=has_design
        )
        counts[state] += 1
        if state == "无证据" and str(task.get("status") or "") == "done":
            fake_done.append(uid)
        if not has_design:
            missing_design.append(uid)
        for ident in case_ids:
            if ident not in test_ids and ident not in unreferenced:
                unreferenced.append(ident)
        rows.append({
            "task_uid": uid,
            "title": _text(task.get("title"), 120),
            "status": str(task.get("status") or ""),
            "design_section": str(task.get("design_section") or ""),
            "state": state,
            "reason": reason,
            "test_ids": case_ids,
            "matched_test_ids": matched,
            "test_files": file_hits,
        })

    blocking = counts["无证据"]
    verdict = "fail" if blocking else "pass"
    summary = (
        f"审计 {len(rows)} 条任务：有证据 {counts['有证据']} / 证据不足 {counts['证据不足']}"
        f" / 无证据 {counts['无证据']}"
        + (f"（其中假完成嫌疑 {len(fake_done)} 条）" if fake_done else "")
    )
    if blocking:
        await rc.emit("node_log", {
            "level": "warn",
            "message": f"JQA 审计发现 {blocking} 条任务无证据",
            "tasks": _unique([row["task_uid"] for row in rows if row["state"] == "无证据"])[:10],
        })

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=blocking,
        targets=_unique([row["task_uid"] for row in rows if row["state"] == "无证据"]),
        evidences={"audit_table": rows},
        metrics={
            "tasks": float(len(rows)),
            "with_evidence": float(counts["有证据"]),
            "insufficient": float(counts["证据不足"]),
            "no_evidence": float(counts["无证据"]),
            "evidence_rate": round(counts["有证据"] / len(rows), 4),
        },
        details={
            "fake_done": fake_done,
            "missing_design_section": _unique(missing_design),
            "unreferenced_test_ids": unreferenced,
            "sources": {"test_artifact": bool(test_text), "workspace": str(support.workspace(rc.run_id))},
        },
    )

async def junior_qa_handler(rc: RoleContext) -> RoleResult:
    """初级 QA（ac）：只看用例过没过，只给 pass / fail。

    失败用例 = issues 里 ``blocker`` 或 ``major``。**这里不给 block**：初级 QA 没有
    判定权，它的职责是把失败用例可复现地摆出来，由上游决定返工还是升级。
    """
    data, issues, error = await _call_review(rc, focus=_FOCUS_JUNIOR, role="junior_qa")
    if error:
        return _fail(f"用例执行未完成：{error}", details={"error": error})

    failed = [
        {
            "task_uid": issue["task_uid"],
            "file": issue["file"],
            "severity": issue["severity"],
            "message": issue["message"],
            "repro": issue["suggestion"],
        }
        for issue in issues
        if issue["severity"] in ("blocker", "major")
    ]
    declared = sum(len(_task_cases(task)) for task in rc.tasks)
    # 用例总数至少要覆盖已经报出来的问题：否则会出现"执行 2 条、失败 5 条"这种自相矛盾的纪要。
    total_cases = max(declared, len(issues))
    passed = max(0, total_cases - len(failed))
    verdict = "fail" if failed else "pass"
    summary = (
        f"执行 {total_cases} 条用例，失败 {len(failed)} 条"
        f"（blocker {sum(1 for item in failed if item['severity'] == 'blocker')}"
        f" / major {sum(1 for item in failed if item['severity'] == 'major')}），"
        f"通过 {passed} 条"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(failed),
        targets=_unique([item["task_uid"] for item in failed]),
        evidences={
            "verdict": verdict,
            "failed_cases": failed,
            "cases": total_cases,
            "passed": passed,
            "model_summary": _text((data or {}).get("summary"), 1000),
        },
        metrics={
            "cases": float(total_cases),
            "failed": float(len(failed)),
            "pass_rate": round(passed / total_cases, 4) if total_cases else 0.0,
        },
        details={"by_severity": _by_severity(issues), "issues": issues},
    )

async def senior_qa_handler(rc: RoleContext) -> RoleResult:
    """高级 QA（rubric）：找初级 QA 找不到的东西，并给出风险排序。

    排序 = ``blocker > major > minor``，同级按"能否定位到文件/任务"优先（可定位的先修，
    因为它们才落得成返工项）。若 issues 为空，这不是"零风险"，而是评审没干活：
    verdict=fail，summary 明确写"没有给出任何风险点，视为未评审"。
    """
    data, issues, error = await _call_review(
        rc, focus=_FOCUS_SENIOR, role="senior_qa", rubric=rc.cfg("rubric", ""),
    )
    if error:
        return _fail(f"高级 QA 未完成：{error}", details={"error": error})

    if not issues:
        await rc.emit("node_log", {
            "level": "warn",
            "message": "senior_qa 给出了零风险结论，按无效评审处理",
        })
        return _fail(
            "没有给出任何风险点，视为未评审：高级 QA 必须回答「哪里最可能先坏」",
            evidences={"verdict": "fail", "risk_areas": [], "blocking": 0, "invalid_review": True},
            metrics={"risk_areas": 0.0, "blocking": 0.0, "invalid_review": 1.0},
            details={"invalid_review": True, "model_summary": _text((data or {}).get("summary"), 500)},
        )

    ordered = sorted(
        issues,
        key=lambda issue: (
            -_SEVERITY_ORDER.get(issue["severity"], 0),
            0 if issue["task_uid"] or issue["file"] else 1,
            issue["task_uid"],
        ),
    )
    risk_areas = [
        {
            "rank": rank,
            "severity": issue["severity"],
            "severity_label": _SEVERITY_CN.get(issue["severity"], issue["severity"]),
            "task_uid": issue["task_uid"],
            "file": issue["file"],
            "risk": issue["message"],
            "suggestion": issue["suggestion"],
            "weight": _SEVERITY_ORDER.get(issue["severity"], 0),
        }
        for rank, issue in enumerate(ordered, start=1)
    ]
    counts = _by_severity(issues)
    blockers = counts["blocker"]
    verdict = "block" if blockers else "pass"
    top = risk_areas[0]
    summary = (
        f"风险排序 {len(risk_areas)} 项（阻塞 {blockers} / 重要 {counts['major']} / 次要 {counts['minor']}），"
        f"首位：{top['severity_label']} · {top['file'] or top['task_uid'] or '运行级'} · "
        f"{_text(top['risk'], 80)}"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=blockers,
        targets=_targets_of(issues, ("blocker",)),
        evidences={
            "verdict": verdict,
            "risk_areas": risk_areas,
            "blocking": blockers,
            "model_summary": _text((data or {}).get("summary"), 1200),
        },
        metrics={
            "risk_areas": float(len(risk_areas)),
            "blocking": float(blockers),
            "risk_weight": float(sum(item["weight"] for item in risk_areas)),
        },
        details={
            "by_severity": counts,
            "risk_areas": risk_areas,
            "invalid_review": False,
        },
    )

async def sqa_reviewer_handler(rc: RoleContext) -> RoleResult:
    """SQA 评审（rubric）：评分要落证据，流程一致性单独查。

    确定性检查（不花模型）：``requirement`` 与 ``design`` 两个工件都得在；需求编号必须
    被设计引用（未被引用的落 ``details["unreferenced"]``）。
    评分：``100 - 25*blocker - 10*major``；``< 60`` → fail；有 blocker → block。
    """
    req_text = support.artifact_text(rc.run_id, "requirement")
    design_text = support.artifact_text(rc.run_id, "design")
    missing = [name for name, text in (("requirement", req_text), ("design", design_text)) if not text]
    if missing:
        return _fail(
            "流程一致性检查失败：缺少工件 " + "、".join(missing) + "，契约链断在这里",
            evidences={"verdict": "fail", "missing_artifacts": missing, "quality_score": 0.0},
            metrics={"quality_score": 0.0},
            details={"missing_artifacts": missing},
        )

    requirement_ids = support.trace_ids(req_text).get("R", [])
    design_ids = _ids_in(design_text)
    unreferenced = [ident for ident in requirement_ids if ident not in design_ids]

    data, issues, error = await _call_review(
        rc, focus=_FOCUS_SQA, rubric=rc.cfg("rubric", ""),
    )
    if error:
        return _fail(f"SQA 评审未完成：{error}", details={"error": error})

    counts = _by_severity(issues)
    score = _clamp(100 - _SCORE_PENALTY["blocker"] * counts["blocker"]
                   - _SCORE_PENALTY["major"] * counts["major"])
    if counts["blocker"]:
        verdict = "block"
    elif score < 60:
        verdict = "fail"
    else:
        verdict = "pass"
    summary = (
        f"质量评分 {score:.0f}（阻塞 {counts['blocker']} / 重要 {counts['major']} / 次要 {counts['minor']}），"
        f"需求 {len(requirement_ids)} 条中未被设计引用 {len(unreferenced)} 条"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=counts["blocker"],
        targets=_targets_of(issues, ("blocker",)),
        evidences={
            "verdict": verdict,
            "quality_score": score,
            "issues": issues,
            "unreferenced": unreferenced,
            "blocking": counts["blocker"],
            "model_summary": _text((data or {}).get("summary"), 1200),
        },
        metrics={
            "quality_score": float(score),
            "blocking": float(counts["blocker"]),
            "major": float(counts["major"]),
            "unreferenced": float(len(unreferenced)),
        },
        details={
            "by_severity": counts,
            "unreferenced": unreferenced,
            "requirement_ids": requirement_ids,
            "artifacts": {"requirement": True, "design": True},
            "score_floor": 60,
        },
    )
