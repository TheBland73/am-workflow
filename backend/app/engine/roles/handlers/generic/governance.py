"""预算、成本、SLO 与评测门。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult


async def budget_governor_handler(rc: RoleContext) -> RoleResult:
    """预算守门：超阈值即拦，不是只报警。"""
    state = support.budget_state(rc.run_id)
    limit = int(rc.cfg("max_tokens", 0) or 0) or int(state.get("budget_tokens") or 0)
    used = int(state.get("used_tokens") or 0)
    ratio = (used / limit) if limit > 0 else float(state.get("ratio") or 0.0)
    warn_ratio = float(rc.cfg("warn_ratio", 0.8) or 0.8)
    stop_ratio = float(rc.cfg("stop_ratio", 1.0) or 1.0)
    on_exceed = str(rc.cfg("on_exceed", "stop") or "stop")

    if limit <= 0:
        return RoleResult(verdict="pass", summary="未设置预算上限，跳过拦截",
                          evidences={"budget": 0, "used": used, "ratio": 0.0},
                          metrics={"used_tokens": float(used)})
    if ratio >= stop_ratio or used >= limit:
        verdict = "fail" if on_exceed == "stop" else "pass"
        summary = f"预算已用尽（{used}/{limit}，{ratio:.0%}）" + (
            "，停止执行" if on_exceed == "stop" else "，按策略降级继续")
    elif ratio >= warn_ratio:
        verdict = "pass"
        summary = f"预算告警（{used}/{limit}，{ratio:.0%}），建议降级模型或缩小上下文"
    else:
        verdict = "pass"
        summary = f"预算正常（{used}/{limit}，{ratio:.0%}）"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"budget": limit, "used": used, "ratio": round(ratio, 4)},
        metrics={"used_tokens": float(used), "budget_ratio": round(ratio, 4)},
        details={"on_exceed": on_exceed, "remaining": max(0, limit - used)},
        blocking=1 if verdict == "fail" else 0,
    )

async def cost_governor_handler(rc: RoleContext) -> RoleResult:
    """成本守门：成本异常触发调查，不直接停。"""
    state = support.budget_state(rc.run_id)
    run = support.run_row(rc.run_id) or {}
    used = int(state.get("used_tokens") or 0)
    max_cost = int(rc.cfg("max_cost", 0) or 0)
    per_stage = {str(run.get("current_phase") or "unknown"): used}
    verdict = "pass"
    summary = f"本次消耗 {used} tokens（{state.get('attempts', 0)} 次尝试）"
    if max_cost and used > max_cost:
        verdict = "fail"
        summary = f"成本超预算：{used} > {max_cost}"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"cost": used, "per_stage": per_stage},
        metrics={"cost_tokens": float(used), "attempts": float(state.get("attempts") or 0)},
        details={"max_cost": max_cost},
        blocking=1 if verdict == "fail" else 0,
    )

def _parse_deadline(raw: Any, run: dict) -> datetime | None:
    """deadline 支持 ISO 时间串，或「多少分钟后」的秒数。"""
    if raw in (None, ""):
        return None
    text = str(raw).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        created = run.get("created_at")
        try:
            base = datetime.fromisoformat(str(created)) if created else datetime.now(timezone.utc)
        except ValueError:
            base = datetime.now(timezone.utc)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        return base + timedelta(seconds=float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

async def slo_guard_handler(rc: RoleContext) -> RoleResult:
    """时延守门：超时是降级信号，不是失败信号（除非策略要求停）。"""
    run = support.run_row(rc.run_id) or {}
    deadline = _parse_deadline(rc.cfg("deadline"), run)
    now = datetime.now(timezone.utc)
    if deadline is None:
        return RoleResult(verdict="pass", summary="未设置截止时间，跳过时延检查",
                          evidences={"deadline": None, "elapsed_s": 0.0})

    created = run.get("created_at")
    try:
        started = datetime.fromisoformat(str(created)) if created else now
    except ValueError:
        started = now
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    elapsed = (now - started).total_seconds()
    left = (deadline - now).total_seconds()
    on_exceed = str(rc.cfg("on_exceed", "degrade") or "degrade")
    if left <= 0:
        verdict = "fail" if on_exceed == "stop" else "pass"
        summary = f"已超截止时间 {-left:.0f}s" + ("，停止" if on_exceed == "stop" else "，按策略降级")
    else:
        verdict = "pass"
        summary = f"距截止还有 {left:.0f}s（已用 {elapsed:.0f}s）"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"deadline": deadline.isoformat(timespec="seconds"),
                   "elapsed_s": round(elapsed, 1)},
        metrics={"elapsed_s": round(elapsed, 1), "remaining_s": round(left, 1)},
        details={"on_exceed": on_exceed},
        blocking=1 if verdict == "fail" else 0,
    )

_SCORE_RE = re.compile(r"(?:score|得分|准确率|通过率|pass[_\s]?rate)\s*[:=]\s*([\d.]+)", re.I)

async def eval_gate_handler(rc: RoleContext) -> RoleResult:
    """评测门：跑评测命令，分数低于阈值或低于基线即不许发布。"""
    command = str(rc.cfg("command") or "")
    if not command:
        return RoleResult(verdict="fail", summary="缺少 config.command，无法评测", blocking=1)
    result = await support.run_command(rc.run_id, command,
                                       timeout_s=int(rc.cfg("timeout_s", 600) or 600))
    output = str(result.get("output") or "")
    match = _SCORE_RE.search(output)
    threshold = float(rc.cfg("threshold", 0) or 0)
    baseline = float(rc.cfg("baseline", 0) or 0)
    if match is None:
        return RoleResult(
            verdict="fail", blocking=1,
            summary="评测输出里没有可解析的分数（需要形如 score: 0.87）",
            evidences={"scores": None, "threshold": threshold,
                       "output_tail": output[-1500:]},
        )
    score = float(match.group(1))
    reasons: list[str] = []
    if threshold and score < threshold:
        reasons.append(f"低于阈值 {threshold}")
    if baseline and score < baseline:
        reasons.append(f"低于基线 {baseline}（回归）")
    verdict = "fail" if reasons else "pass"
    return RoleResult(
        verdict=verdict,
        summary=(f"评测 {score} 不达标：" + "、".join(reasons) if reasons
                 else f"评测 {score} 达标（阈值 {threshold or '未设'}）"),
        evidences={"scores": score, "threshold": threshold,
                   "regressions": reasons, "output_tail": output[-1200:]},
        metrics={"score": score, "threshold": threshold},
        details={"baseline": baseline},
        blocking=1 if verdict == "fail" else 0,
    )
