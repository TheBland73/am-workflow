"""成本口径：token 汇总、价格表、attempt 明细与估算成本。"""

from __future__ import annotations

from sqlalchemy import func

from app.db.models import ModelEntry, Node, NodeAttempt, ProviderConfig, Run

from .common import (
    COST_MISSING_NOTE,
    COST_NOTE,
)


def _tokens_by_run(
    s, window: dict | None = None, run_ids: list[str] | None = None,
) -> dict[str, tuple[int, int]]:
    q = (
        s.query(
            Node.run_id,
            func.coalesce(func.sum(NodeAttempt.tokens_in), 0),
            func.coalesce(func.sum(NodeAttempt.tokens_out), 0),
        )
        .join(NodeAttempt, NodeAttempt.node_id == Node.id)
        .join(Run, Run.id == Node.run_id)
    )
    if run_ids is not None:
        if not run_ids:
            return {}
        q = q.filter(Node.run_id.in_(run_ids))
    elif window is not None:
        q = q.filter(Run.created_at >= window["start"], Run.created_at < window["end"])
    else:
        raise ValueError("_tokens_by_run 需要 window 或 run_ids")
    return {
        str(run_id): (int(tin or 0), int(tout or 0))
        for run_id, tin, tout in q.group_by(Node.run_id).all()
    }


def _prices(s) -> dict[int, dict]:
    rows = (
        s.query(
            ModelEntry.id, ModelEntry.model_name, ModelEntry.price_in, ModelEntry.price_out,
            ProviderConfig.name,
        )
        .outerjoin(ProviderConfig, ProviderConfig.id == ModelEntry.provider_id)
        .all()
    )
    return {
        int(row[0]): {
            "model_name": row[1] or "",
            "provider": row[4] or "",
            "price_in": float(row[2] or 0.0),
            "price_out": float(row[3] or 0.0),
        }
        for row in rows
    }


def _attempt_rows(s, window: dict | None = None, run_ids: list[str] | None = None):
    """(model_id, run_id, tokens_in, tokens_out) 的原始分组行，供成本/模型统计复用。"""
    q = (
        s.query(
            NodeAttempt.model_id,
            Node.run_id,
            func.coalesce(func.sum(NodeAttempt.tokens_in), 0),
            func.coalesce(func.sum(NodeAttempt.tokens_out), 0),
            func.count(NodeAttempt.id),
        )
        .join(Node, Node.id == NodeAttempt.node_id)
        .join(Run, Run.id == Node.run_id)
    )
    if run_ids is not None:
        if not run_ids:
            return []
        q = q.filter(Node.run_id.in_(run_ids))
    elif window is not None:
        q = q.filter(Run.created_at >= window["start"], Run.created_at < window["end"])
    else:
        raise ValueError("_attempt_rows 需要 window 或 run_ids")
    return q.group_by(NodeAttempt.model_id, Node.run_id).all()


def _cost(in_tokens: int, out_tokens: int, price: dict | None) -> float:
    if not price:
        return 0.0
    return in_tokens / 1_000_000 * price["price_in"] + out_tokens / 1_000_000 * price["price_out"]


def _priced_model_ids(rows, prices: dict[int, dict]) -> set[int]:
    """本统计范围内真正成交过、且配了非零单价的模型集合。

    `available` 按「当前范围」判定而不是「库里存在过付费模型」：某个窗口里如果只有
    未配单价的模型，成本就应当显示为空，而不是给出一个 0 元结论。
    """
    ids: set[int] = set()
    for model_id, *_rest in rows:
        if model_id is None:
            continue
        price = prices.get(int(model_id))
        if price and (price["price_in"] or price["price_out"]):
            ids.add(int(model_id))
    return ids


def _cost_meta(priced_models: int) -> dict:
    return {
        "available": priced_models > 0,
        "currency": None,
        "priced_models": priced_models,
        "note": COST_NOTE if priced_models else COST_MISSING_NOTE,
    }
