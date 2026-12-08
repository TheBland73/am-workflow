"""对辩。"""

from __future__ import annotations

from app.engine.roles.spec import RoleContext, RoleResult

from .calls import (
    _call_review,
)
from .issue_normalize import (
    _as_int,
    _blocker_key,
    _fail,
    _targets_of,
    _text,
    _unique,
)


async def debate_handler(rc: RoleContext) -> RoleResult:
    """多视角辩论（rubric）：按轮次让每个 stance 出对抗意见，用"有没有新 blocker"判收敛。

    每轮对每个 stance 调一次 ``_run_review``（同一回路，立场标题与上一轮阻塞点通过
    config + feedback 注入）。某轮之后没有**新的** blocker 级问题 → 已收敛。
    达到轮次上限仍未收敛 → fail；已收敛但仍有 blocker 留场 → block。
    """
    rounds = max(1, min(6, _as_int(rc.cfg("rounds", 2), 2)))
    stances = rc.tasks_of("stance") or list(rc.tasks)
    if not stances:
        configured = rc.cfg("stances") or []
        stances = [
            {"task_uid": f"S{index}", "title": _text(item, 120)}
            for index, item in enumerate(configured if isinstance(configured, list) else [], start=1)
        ]
    if not stances:
        return _fail("没有立场任务，无法开始辩论：一个没有立场的辩论只会输出平均意见")

    stance_log: list[dict] = []
    round_log: list[dict] = []
    known_blockers: list[str] = []
    last_blockers: list[dict] = []
    errors: list[str] = []
    converged = False
    executed = 0

    for round_no in range(1, rounds + 1):
        executed = round_no
        round_blockers: list[dict] = []
        new_keys: list[str] = []
        ok_calls = 0
        previous = "；".join(known_blockers[:6]) or "（无）"
        for task in stances:
            uid = str(task.get("task_uid") or "")
            title = _text(task.get("title") or uid or "未命名立场", 120)
            focus = (
                f"第 {round_no}/{rounds} 轮辩论：你代表「{title}」这一方，只提可定位的反对意见"
                f"（文件/章节/任务号）；上一轮已提出的阻塞点：{previous}。"
            )
            data, issues, error = await _call_review(
                rc, focus=focus, round=round_no, max_rounds=rounds,
                stance=title, task_uid=uid,
            )
            if error:
                errors.append(f"{title}：{error}")
                stance_log.append({
                    "round": round_no, "task_uid": uid, "stance": title,
                    "error": _text(error, 200), "blockers": 0, "issues": [],
                })
                continue
            ok_calls += 1
            blockers = [issue for issue in issues if issue["severity"] == "blocker"]
            for issue in blockers:
                key = _blocker_key(issue)
                if key and key not in known_blockers and key not in new_keys:
                    new_keys.append(key)
            round_blockers.extend(blockers)
            stance_log.append({
                "round": round_no,
                "task_uid": uid,
                "stance": title,
                "verdict": str((data or {}).get("verdict") or ""),
                "summary": _text((data or {}).get("summary"), 300),
                "blockers": len(blockers),
                "issues": [
                    {"severity": issue["severity"], "task_uid": issue["task_uid"],
                     "file": issue["file"], "message": _text(issue["message"], 200)}
                    for issue in issues[:8]
                ],
            })
        if ok_calls == 0:
            return _fail(
                f"第 {round_no} 轮全部评审调用失败：{errors[-1] if errors else '未知错误'}",
                details={"errors": errors[-5:], "round": round_no},
            )
        round_log.append({
            "round": round_no, "stances": ok_calls,
            "blockers": len(round_blockers), "new_blockers": len(new_keys),
        })
        last_blockers = round_blockers
        if not new_keys:  # 本轮没有新论据 → 收敛（首轮即无 blocker 也收敛）
            converged = True
            break
        known_blockers = _unique(known_blockers + new_keys)

    outstanding_targets = _targets_of(last_blockers, ("blocker",))
    verdict = "pass" if converged and not last_blockers else ("block" if converged else "fail")
    if not converged:
        summary = (
            f"{executed} 轮辩论仍未收敛（每轮都有新的阻塞论据），"
            f"最后轮 {len(last_blockers)} 个阻塞项，需要人工定夺或缩小争议范围"
        )
    elif last_blockers:
        summary = (
            f"{executed} 轮辩论已收敛，但仍有 {len(last_blockers)} 个阻塞项留场："
            f"{_text(last_blockers[0]['message'], 100)}"
        )
    else:
        summary = f"{executed} 轮辩论已收敛，无遗留阻塞项"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(last_blockers),
        targets=outstanding_targets,
        evidences={
            "stances": stance_log[-40:],
            "converged": converged,
            "rounds": executed,
            "outstanding_blockers": [
                {"task_uid": item["task_uid"], "file": item["file"],
                 "message": _text(item["message"], 300)}
                for item in last_blockers[:12]
            ],
        },
        metrics={
            "rounds": float(executed),
            "stance_reviews": float(len(stance_log)),
            "blockers": float(len(last_blockers)),
            "converged": 1.0 if converged else 0.0,
        },
        details={
            "round_log": round_log,
            "known_blockers": known_blockers,
            "errors": errors[-5:],
            "stance_count": len(stances),
            "round_limit": rounds,
        },
    )
