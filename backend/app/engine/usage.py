"""Token 计量与 run 级预算（设计规格 §5.2）。"""
from __future__ import annotations

from sqlalchemy import func

from app.db.base import session_scope
from app.db.models import Node, NodeAttempt, Run
from app.llm.types import Usage


class BudgetExceededError(RuntimeError):
    pass


# 旧名保留：`tests/` 与第三方调用点仍在用；下个版本删
BudgetExceeded = BudgetExceededError


def add_attempt_usage(attempt_id: int, usage: Usage, *, model_id: int | None = None) -> None:
    """累加 attempt 的 token，并记录实际使用的模型（用于成本归集）。"""
    with session_scope() as s:
        attempt = s.get(NodeAttempt, attempt_id)
        if attempt:
            attempt.tokens_in += usage.input_tokens
            attempt.tokens_out += usage.output_tokens
            attempt.cached_tokens = int(attempt.cached_tokens or 0) + usage.cached_tokens
            if model_id is not None:
                attempt.model_id = model_id


def consume_run_budget(run_id: str, usage: Usage) -> int:
    """从预算扣减，返回剩余；预算耗尽时抛 BudgetExceededError（转人工）。"""
    with session_scope() as s:
        run = s.get(Run, run_id)
        if not run:
            return 0
        run.budget_tokens -= usage.total
        remaining = run.budget_tokens
    if remaining <= 0:
        raise BudgetExceededError(f"运行 token 预算已耗尽（剩余 {remaining}）")
    return remaining


def run_usage(run_id: str) -> dict:
    with session_scope() as s:
        used = (
            s.query(
                func.coalesce(
                    func.sum(NodeAttempt.tokens_in) + func.sum(NodeAttempt.tokens_out), 0
                )
            )
            .join(Node, Node.id == NodeAttempt.node_id)
            .filter(Node.run_id == run_id)
            .scalar()
            or 0
        )
        run = s.get(Run, run_id)
        remaining = run.budget_tokens if run else 0
    return {"used": int(used), "remaining": remaining}
