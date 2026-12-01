"""用量面：按模型/按天拆分的 token 与费用。"""

from __future__ import annotations

from sqlalchemy import func

from app.db.base import session_scope
from app.db.models import Node, NodeAttempt, Run

from .common import (
    _window,
    router,
)
from .cost import (
    _attempt_rows,
    _cost,
    _cost_meta,
    _priced_model_ids,
    _prices,
)


@router.get("/analytics/usage")
def analytics_usage(days: int = 7, start: str | None = None, end: str | None = None) -> dict:
    """Token 与成本：总量 + 按模型拆分（模型未知的归入 `model_id: null`）。"""
    window = _window(days, start, end)
    with session_scope() as s:
        prices = _prices(s)
        rows = _attempt_rows(s, window)
        model_attempts = (
            s.query(NodeAttempt.model_id, func.count(NodeAttempt.id))
            .join(Node, Node.id == NodeAttempt.node_id)
            .join(Run, Run.id == Node.run_id)
            .filter(Run.created_at >= window["start"], Run.created_at < window["end"])
            .group_by(NodeAttempt.model_id)
            .all()
        )

    attempts_by_model = {row[0]: int(row[1]) for row in model_attempts}
    by_model: dict[int | None, dict] = {}
    for model_id, _run_id, tin, tout, _count in rows:
        key = int(model_id) if model_id is not None else None
        cost = _cost(int(tin), int(tout), prices.get(key) if key is not None else None)
        item = by_model.setdefault(
            key, {"model_id": key, "model_name": "", "provider": "", "tokens_in": 0,
                  "tokens_out": 0, "total": 0, "attempts": 0, "cost": 0.0},
        )
        item["tokens_in"] += int(tin)
        item["tokens_out"] += int(tout)
        item["total"] += int(tin) + int(tout)
        item["cost"] += cost

    total_tokens = sum(item["total"] for item in by_model.values())
    known = {int(k) for k in by_model if k is not None}
    # 有 attempt 但从未归因到具体模型的：单独保留一个 null 行，避免 token 总数对不上。
    if None in by_model:
        item = by_model[None]
        item["model_name"] = "未记录模型"
        item["attempts"] = attempts_by_model.get(None, 0)
    for model_id in known:
        item = by_model[model_id]
        if model_id in prices:
            item["model_name"] = prices[model_id]["model_name"]
            item["provider"] = prices[model_id]["provider"]
        else:  # 模型已被删除：保留 token 记录，标注名称缺失
            item["model_name"] = f"已删除模型 #{model_id}"
        item["attempts"] = attempts_by_model.get(model_id, 0)

    items = sorted(by_model.values(), key=lambda row: row["total"], reverse=True)
    # 丢掉「0 token 且没有归因模型」的空行（PASS / HUMAN_GATE 这类不调模型的 attempt）。
    items = [
        item for item in items
        if item["total"] > 0 or (item["model_id"] is not None and item["attempts"] > 0)
    ]
    for item in items:
        item["ratio"] = round(item["total"] / total_tokens, 4) if total_tokens else 0.0
        item["cost"] = round(item["cost"], 8)

    tokens_in = sum(item["tokens_in"] for item in items)
    tokens_out = sum(item["tokens_out"] for item in items)
    cost_total = sum(item["cost"] for item in items)
    unpriced = sum(
        item["total"] for item in items
        if item["model_id"] is None
        or item["model_id"] not in prices
        or not (prices[item["model_id"]]["price_in"] or prices[item["model_id"]]["price_out"])
    )
    return {
        "window": window["payload"],
        "tokens": {"input": tokens_in, "output": tokens_out, "total": tokens_in + tokens_out},
        "by_model": items,
        "cost": {
            **_cost_meta(len(_priced_model_ids(rows, prices))),
            "estimated_cost": round(cost_total, 8),
            "unpriced_tokens": unpriced,
            "by_model": [
                {"model_id": i["model_id"], "model_name": i["model_name"],
                 "provider": i["provider"], "cost": i["cost"],
                 "total_tokens": i["total"]}
                for i in items if i["cost"] > 0
            ],
        },
    }
