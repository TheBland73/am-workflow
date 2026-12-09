"""Token 与美元计量、run 级双轨预算（S18 · 03 R9 / 设计规格 §5.2）。

token 轨保持原硬行为：耗尽抛 `BudgetExceededError`（run failed，人调大预算再跑）。
美元轨默认关（`AM_BUDGET_USD=0`）；开启且 `runs.budget_usd > 0` 时超限抛
`BudgetExtensionRequiredError`，由调度器开 `budget_extension` 门转人工，而不是直接失败。
CLI adapter 的估算用量（`Usage.estimated`）只进报表，不参与美元硬门。
"""
from __future__ import annotations

from sqlalchemy import func

from app.config import settings
from app.db.base import session_scope
from app.db.models import ModelEntry, Node, NodeAttempt, Run
from app.llm.types import Usage


class BudgetExceededError(RuntimeError):
    pass


# 旧名保留：`tests/` 与第三方调用点仍在用；下个版本删
BudgetExceeded = BudgetExceededError


class BudgetExtensionRequiredError(BudgetExceededError):
    """美元预算超限：调度器据此开 `budget_extension` 门，payload 供前端展示。"""

    code = "E_BUDGET_USD_EXCEEDED"

    def __init__(self, payload: dict) -> None:
        self.payload = payload
        super().__init__(
            f"美元预算已耗尽（used {payload.get('used_usd', 0):.6f} / "
            f"limit {payload.get('limit_usd', 0):.6f} USD）"
        )


def _usd_for(usage: Usage, price_in: float, price_out: float) -> float:
    """与 analytics.cost 同口径：单价按每百万 token。估算用量不计美元。"""
    if usage.estimated:
        return 0.0
    return (usage.input_tokens / 1_000_000 * price_in
            + usage.output_tokens / 1_000_000 * price_out)


def add_attempt_usage(attempt_id: int, usage: Usage, *, model_id: int | None = None) -> None:
    """累加 attempt 的 token 与美元，并记录实际使用的模型（用于成本归集）。"""
    with session_scope() as s:
        attempt = s.get(NodeAttempt, attempt_id)
        if attempt:
            attempt.tokens_in += usage.input_tokens
            attempt.tokens_out += usage.output_tokens
            attempt.cached_tokens = int(attempt.cached_tokens or 0) + usage.cached_tokens
            effective_model_id = model_id if model_id is not None else attempt.model_id
            if model_id is not None:
                attempt.model_id = model_id
            model = s.get(ModelEntry, effective_model_id) if effective_model_id else None
            usd = 0.0
            if model is not None:
                usd = _usd_for(usage, float(model.price_in or 0), float(model.price_out or 0))
            attempt.usd = float(attempt.usd or 0) + usd


def _used_tokens(s, run_id: str) -> int:
    return int(
        s.query(
            func.coalesce(func.sum(NodeAttempt.tokens_in) + func.sum(NodeAttempt.tokens_out), 0)
        )
        .join(Node, Node.id == NodeAttempt.node_id)
        .filter(Node.run_id == run_id)
        .scalar()
        or 0
    )


def _used_usd(s, run_id: str) -> float:
    return float(
        s.query(func.coalesce(func.sum(NodeAttempt.usd), 0.0))
        .join(Node, Node.id == NodeAttempt.node_id)
        .filter(Node.run_id == run_id)
        .scalar()
        or 0.0
    )


def consume_run_budget(run_id: str, usage: Usage) -> int:
    """从预算扣减，返回剩余 token。

    token 耗尽抛 `BudgetExceededError`；美元轨开启且超限时抛
    `BudgetExtensionRequiredError`（它是前者的子类，旧的 reason_code=budget 兜底仍成立）。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        if not run:
            return 0
        run.budget_tokens -= usage.total
        remaining = run.budget_tokens
        used_tokens = _used_tokens(s, run_id)
        used_usd = _used_usd(s, run_id)
        limit_usd = float(run.budget_usd or 0.0)
    if remaining <= 0:
        raise BudgetExceededError(f"运行 token 预算已耗尽（剩余 {remaining}）")
    if (settings.budget_usd_enabled and limit_usd > 0
            and not usage.estimated and used_usd > limit_usd):
        raise BudgetExtensionRequiredError({
            "used_tokens": used_tokens,
            "limit_tokens": used_tokens + max(0, remaining),
            "used_usd": round(used_usd, 6),
            "limit_usd": round(limit_usd, 6),
            "requested_extra": round(max(limit_usd, 0.01), 6),
        })
    return remaining


def run_usage(run_id: str) -> dict:
    with session_scope() as s:
        used = _used_tokens(s, run_id)
        used_usd = _used_usd(s, run_id)
        run = s.get(Run, run_id)
        remaining = run.budget_tokens if run else 0
        budget_usd = float(run.budget_usd or 0.0) if run else 0.0
    return {
        "used": int(used),
        "remaining": remaining,
        "used_usd": round(used_usd, 6),
        "budget_usd": round(budget_usd, 6),
        "usd_enabled": bool(settings.budget_usd_enabled and budget_usd > 0),
    }
