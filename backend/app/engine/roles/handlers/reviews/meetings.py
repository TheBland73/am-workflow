"""评审会议。"""

from __future__ import annotations

from app.engine.roles.spec import RoleContext, RoleResult

from .calls import (
    _call_review,
)
from .issue_normalize import (
    _SEVERITY_ORDER,
    _as_int,
    _by_severity,
    _fail,
    _targets_of,
    _text,
)
from .panels import (
    _FOCUS_MEETING,
)
from .tasks import (
    _task_index,
    _task_role,
)


async def review_meeting_handler(rc: RoleContext) -> RoleResult:
    """评审会（rubric）：整体结论 + 会议纪要 + 决策 + 行动项。

    纪要按 review 槽位逐个视角记录（视角 = 任务标题，结论 = 该视角名下的意见分级）；
    行动项必须带 ``owner``（任务角色）、``action``、``acceptance``。
    没有任何行动项 → fail：没有行动项的评审等于没开。
    """
    data, issues, error = await _call_review(
        rc, focus=_FOCUS_MEETING, participants=rc.cfg("participants", []),
    )
    if error:
        return _fail(f"评审会未开成：{error}", details={"error": error})

    review_tasks = rc.tasks_of("review") or list(rc.tasks)
    index = _task_index(rc.tasks)
    participants = rc.cfg("participants") or []
    minutes: list[dict] = []

    if review_tasks:
        for task in review_tasks:
            uid = str(task.get("task_uid") or "")
            own = [issue for issue in issues if issue["task_uid"] == uid]
            counts = _by_severity(own)
            if counts["blocker"]:
                view_verdict = "有阻塞意见"
            elif counts["major"] or counts["minor"]:
                view_verdict = "有改进意见"
            else:
                view_verdict = "无异议"
            minutes.append({
                "task_uid": uid,
                "perspective": _text(task.get("title") or uid, 120),
                "role": _task_role(task),
                "verdict": view_verdict,
                "key_points": [_text(issue["message"], 200) for issue in own[:5]],
            })
        # 没挂到具体视角名下的意见不能丢：单列一行"整体评审"，否则会出现
        # "每个视角都无异议、整体却阻塞"的纪要。
        claimed = {str(task.get("task_uid") or "") for task in review_tasks}
        floating = [issue for issue in issues if not issue["task_uid"] or issue["task_uid"] not in claimed]
        if floating:
            minutes.append({
                "task_uid": "",
                "perspective": "整体评审",
                "role": "review",
                "verdict": "有阻塞意见" if any(item["severity"] == "blocker" for item in floating) else "有改进意见",
                "key_points": [_text(item["message"], 200) for item in floating[:5]],
            })
    else:
        # 没挂 review 任务时也要留纪要：用配置里的参会人，或整体视角兜底。
        names = [_text(item, 120) if isinstance(item, str) else _text(item.get("name"), 120)
                 for item in participants] if isinstance(participants, list) else []
        for name in names or ["整体评审"]:
            minutes.append({
                "task_uid": "", "perspective": name or "整体评审", "role": "review",
                "verdict": "已出具意见" if issues else "无异议", "key_points": [],
            })

    ordered = sorted(
        issues,
        key=lambda issue: (-_SEVERITY_ORDER.get(issue["severity"], 0), issue["task_uid"]),
    )
    actions: list[dict] = []
    for issue in ordered[:12]:
        uid = issue["task_uid"]
        owner = _task_role(index[uid]) if uid in index else str(rc.cfg("owner") or "review")
        action = issue["suggestion"] or issue["message"]
        acceptance = (
            f"复跑 {uid} 的验收用例并通过，且 {issue['file'] or '相关文件'} 不再出现该问题"
            if uid else f"补齐 {issue['file'] or '相关位置'} 的整改证据"
        )
        actions.append({
            "owner": owner,
            "task_uid": uid,
            "file": issue["file"],
            "action": action,
            "acceptance": acceptance,
            "severity": issue["severity"],
        })

    counts = _by_severity(issues)
    decisions: list[dict] = [{
        "decision": f"整体结论：{'阻塞' if counts['blocker'] else '通过'}",
        "reason": _text((data or {}).get("summary"), 500),
    }]
    if counts["blocker"]:
        decisions.append({
            "decision": f"{len(_targets_of(issues, ('blocker',)))} 个任务返工后再评审",
            "reason": f"存在 {counts['blocker']} 个阻塞项，行动项已分配到任务角色",
        })

    if counts["blocker"]:
        verdict = "block"
    elif not actions:
        verdict = "fail"
    else:
        verdict = "pass"
    if actions:
        summary = (
            f"评审会：{len(minutes)} 个视角，{len(actions)} 条行动项"
            f"（阻塞 {counts['blocker']} / 重要 {counts['major']}），结论{'阻塞' if verdict == 'block' else '有行动项'}"
        )
    else:
        summary = "没有行动项的评审等于没开：纪要写了意见但没人需要改任何东西"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=counts["blocker"],
        targets=_targets_of(issues, ("blocker",)),
        evidences={
            "minutes": minutes,
            "decisions": decisions,
            "actions": actions,
            "verdict": verdict,
            "blocking": counts["blocker"],
        },
        metrics={
            "participants": float(len(minutes)),
            "actions": float(len(actions)),
            "blocking": float(counts["blocker"]),
        },
        details={
            "by_severity": counts,
            "quorum": _as_int(rc.cfg("quorum", 0), 0),
            "review_slots": [task.get("task_uid") for task in review_tasks],
            "model_summary": _text((data or {}).get("summary"), 800),
        },
    )
