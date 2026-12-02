"""循环与监督者。"""

from __future__ import annotations

from typing import Any

from app.engine.roles.spec import RoleContext, RoleResult

from .fanout import (
    _worker_keys,
)
from .values import (
    _as_int,
    _compare,
    _dig,
    _input_view,
    _safe_json,
    _truthy,
)


def _loop_condition(rc: RoleContext, condition: Any) -> bool:
    """退出条件求值：支持 "always" / bool / {"field","op","value"}。"""
    if condition is None:
        return False
    if isinstance(condition, dict):
        field = str(condition.get("field") or "").strip()
        if not field:
            return False
        observed = _dig(_input_view(rc), field)
        return _compare(observed, str(condition.get("op") or "truthy"), condition.get("value"))
    if isinstance(condition, str):
        text = condition.strip().lower()
        if text == "always":
            return True
        if text in ("never", ""):
            return False
        # 字符串条件按真值处理：非空即视为成立。
        return _truthy(text)
    return _truthy(condition)

async def loop_handler(rc: RoleContext) -> RoleResult:
    """循环控制：每轮只回答“再跑一轮”还是“退出”。

    退出条件三条，优先级从高到低：
    1. ``condition`` 成立 → 退出（去 ``exit_to``，可为空=结束）；
    2. ``iteration + 1 >= max_iterations`` → 退出并置 ``exhausted``；
    3. 否则继续（必须给 ``body_to``，否则是本节点的配置错误）。

    本节点不改图，也不判断“有没有进展”—— 进度判断交给上游 gate/supervisor。
    """
    max_iterations = max(1, _as_int(rc.cfg("max_iterations"), 5))
    iteration = _as_int(rc.cfg("iteration"), _as_int((rc.extra or {}).get("iteration"), 0))
    iteration = max(0, iteration)

    body_to = str(rc.cfg("body_to") or "").strip() or None
    exit_to = str(rc.cfg("exit_to") or "").strip() or None
    condition = rc.cfg("condition")

    stop_reason = ""
    exhausted = False
    if _loop_condition(rc, condition):
        stop_reason = "condition_met"
    elif iteration + 1 >= max_iterations:
        stop_reason = "max_iterations"
        exhausted = True
    else:
        stop_reason = "continue"

    details: dict[str, Any] = {
        "iteration": iteration,
        "next_iteration": iteration + 1,
        "max_iterations": max_iterations,
        "stop_reason": stop_reason,
        # 始终落一个布尔，下游编排器不必判断键是否存在。
        "exhausted": exhausted,
        "body_to": body_to,
        "exit_to": exit_to,
        "condition": _safe_json(condition),
    }

    if stop_reason == "continue":
        if not body_to:
            return RoleResult(
                verdict="fail",
                summary="循环没有指定 body_to，无法进入下一轮",
                blocking=1,
                evidences={"iteration": iteration, "exhausted": False, "route": None},
                details={**details, "hint": "配置 body_to（循环体入口）或补一个必然成立的退出条件"},
            )
        return RoleResult(
            verdict="pass",
            summary=f"循环继续：第 {iteration + 1} / {max_iterations} 轮",
            route=body_to,
            evidences={"iteration": iteration, "exhausted": False, "route": body_to,
                        "stop_reason": stop_reason},
            metrics={"iteration": float(iteration)},
            details=details,
        )

    summary = (
        f"循环达到上限 {max_iterations} 轮，强制退出"
        if exhausted
        else f"循环在第 {iteration} 轮满足退出条件"
    )
    return RoleResult(
        verdict="pass",
        summary=summary if exit_to else summary + "（结束）",
        route=exit_to,
        evidences={"iteration": iteration, "exhausted": exhausted, "route": exit_to,
                    "stop_reason": stop_reason},
        metrics={"iteration": float(iteration), "exhausted": 1.0 if exhausted else 0.0},
        details=details,
    )

async def supervisor_handler(rc: RoleContext) -> RoleResult:
    """边看边派：让评审模型判断完成度，再把返工目标映射回候选 worker。

    只派活、不判定质量（质量结论来自 ``_run_review``）。无交集时不能假装收工：
    评审仍阻塞就 ``wait`` 并说明还缺什么。
    """
    candidates = _worker_keys(rc.cfg("candidates"))
    if not candidates:
        return RoleResult(
            verdict="fail",
            summary="监督者没有可派的 worker（candidates 为空）",
            blocking=1,
            details={"hint": "配置 candidates，例如 [\"dev\", \"backend\", \"frontend\"]"},
        )
    objective = str(rc.cfg("objective") or "").strip()
    if not objective:
        return RoleResult(
            verdict="fail",
            summary="监督者缺少 objective，无法判断该派给谁",
            blocking=1,
            evidences={"candidates": candidates},
            details={"hint": "配置 objective（这一阶段要达成的目标）"},
        )

    from app.engine import runners as runners_mod

    try:
        data = await runners_mod._run_review(rc.node)
    except runners_mod.NodeFailureError as exc:
        return RoleResult(
            verdict="fail",
            summary=f"监督者取不到评审结论：{exc}",
            blocking=1,
            evidences={"candidates": candidates},
            details={"objective": objective, "fatal": bool(getattr(exc, "fatal", False))},
        )

    verdict = str(data.get("verdict") or "").strip().lower()
    targets = [str(item) for item in (data.get("targets") or [])]
    chosen = [item for item in targets if item in candidates]
    remaining = [item for item in candidates if item not in chosen]

    evidences = {
        "candidates": candidates,
        "chosen": chosen,
        "remaining": remaining,
        "review_verdict": verdict,
        "review_summary": str(data.get("summary") or "")[:400],
    }
    details: dict[str, Any] = {
        "objective": objective[:400],
        "targets": targets,
        "issues": data.get("issues"),
        "blocking": data.get("blocking"),
    }

    if chosen:
        route: Any = chosen[0] if len(chosen) == 1 else chosen
        return RoleResult(
            verdict="pass",
            summary=f"派活给 {', '.join(chosen)}（评审 {verdict or '未知'}）",
            route=route,
            targets=chosen,
            evidences=evidences,
            metrics={"chosen": float(len(chosen)), "remaining": float(len(remaining))},
            details=details,
        )

    if verdict == "pass":
        details["needs"] = ""
        return RoleResult(
            verdict="pass",
            summary="评审通过，无需再派活",
            route=None,
            evidences=evidences,
            details=details,
        )

    if targets:
        needs = f"评审要求返工 {', '.join(targets[:8])}，但这些目标都不在候选 worker 里"
    else:
        needs = "评审阻塞但没有给出返工目标，需要人工指派"
    return RoleResult(
        verdict="wait",
        summary=f"暂无可派的返工目标（{needs}）",
        evidences=evidences,
        details={**details, "needs": needs},
    )
