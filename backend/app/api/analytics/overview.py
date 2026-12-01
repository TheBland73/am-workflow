"""总览面：概览、趋势、状态分布。"""

from __future__ import annotations

from datetime import date, timedelta

from app.db.base import session_scope
from app.db.models import Run

from .common import (
    FAILED_STATUS,
    RUN_STATUSES,
    SUCCESS_STATUS,
    _window,
    router,
)
from .cost import (
    _attempt_rows,
    _cost,
    _cost_meta,
    _priced_model_ids,
    _prices,
    _tokens_by_run,
)
from .counts import (
    _durations,
    _status_counts,
)


@router.get("/analytics/overview")
def analytics_overview(days: int = 7, start: str | None = None, end: str | None = None) -> dict:
    """统计卡片：运行数与状态、成功率、平均耗时、Token 与成本。"""
    window = _window(days, start, end)
    with session_scope() as s:
        counts = _status_counts(s, window)
        total = sum(counts.values())
        durations = _durations(s, window)
        tokens = {"input": 0, "output": 0}
        for tin, tout in _tokens_by_run(s, window).values():
            tokens["input"] += tin
            tokens["output"] += tout
        prices = _prices(s)
        rows = _attempt_rows(s, window)
        cost_total = 0.0
        unpriced_tokens = 0
        for model_id, _run_id, tin, tout, _attempts in rows:
            price = prices.get(int(model_id)) if model_id is not None else None
            if price is None or not (price["price_in"] or price["price_out"]):
                unpriced_tokens += int(tin) + int(tout)
                continue
            cost_total += _cost(int(tin), int(tout), price)
        cost = _cost_meta(len(_priced_model_ids(rows, prices)))

    return {
        "window": window["payload"],
        "runs": {
            "total": total,
            "finished": counts.get(SUCCESS_STATUS, 0),
            "failed": counts.get(FAILED_STATUS, 0),
            "running": counts.get("running", 0),
            "paused": counts.get("paused", 0),
            "waiting_human": counts.get("waiting_human", 0),
            "stopped": counts.get("stopped", 0),
            "created": counts.get("created", 0),
        },
        "success_rate": round(counts.get(SUCCESS_STATUS, 0) / total, 4) if total else 0.0,
        "duration": durations,
        "tokens": {
            "input": tokens["input"],
            "output": tokens["output"],
            "total": tokens["input"] + tokens["output"],
        },
        "cost": {**cost, "estimated_cost": round(cost_total, 8), "unpriced_tokens": unpriced_tokens},
    }


@router.get("/analytics/trends")
def analytics_trends(days: int = 7, start: str | None = None, end: str | None = None) -> dict:
    """按天趋势：运行数 / 成功 / 失败 / token；没有记录的日期补 0。"""
    window = _window(days, start, end)
    buckets: dict[date, dict] = {}
    cursor = window["start_date"]
    while cursor <= window["end_date"]:
        buckets[cursor] = {"date": cursor.isoformat(), "runs": 0, "finished": 0, "failed": 0,
                           "tokens_in": 0, "tokens_out": 0}
        cursor += timedelta(days=1)

    with session_scope() as s:
        rows = (
            s.query(Run.id, Run.created_at, Run.status)
            .filter(Run.created_at >= window["start"], Run.created_at < window["end"])
            .order_by(Run.created_at.asc())
            .all()
        )
        tokens = _tokens_by_run(s, window)

    for run_id, created_at, status in rows:
        item = buckets.get(created_at.date())
        if item is None:  # 理论上不会发生；跨窗数据兜底，不丢也不崩
            continue
        item["runs"] += 1
        if status == SUCCESS_STATUS:
            item["finished"] += 1
        elif status == FAILED_STATUS:
            item["failed"] += 1
        tin, tout = tokens.get(str(run_id), (0, 0))
        item["tokens_in"] += tin
        item["tokens_out"] += tout

    items = []
    for bucket in buckets.values():
        items.append({**bucket, "total_tokens": bucket["tokens_in"] + bucket["tokens_out"]})
    return {
        "window": window["payload"],
        "items": items,
        "totals": {
            "runs": sum(i["runs"] for i in items),
            "finished": sum(i["finished"] for i in items),
            "failed": sum(i["failed"] for i in items),
            "tokens_in": sum(i["tokens_in"] for i in items),
            "tokens_out": sum(i["tokens_out"] for i in items),
            "total_tokens": sum(i["total_tokens"] for i in items),
        },
    }


@router.get("/analytics/status-distribution")
def analytics_status_distribution(
    days: int = 7, start: str | None = None, end: str | None = None,
) -> dict:
    """运行状态分布。状态键与数据库一致，前端负责中文标签。"""
    window = _window(days, start, end)
    with session_scope() as s:
        counts = _status_counts(s, window)
    # 只统计 API 白名单内的状态：未知状态不展示，避免前端点进去被 recent-runs 400。
    total = sum(counts.get(status, 0) for status in RUN_STATUSES)
    items = [
        {
            "status": status,
            "count": counts.get(status, 0),
            "ratio": round(counts.get(status, 0) / total, 4) if total else 0.0,
        }
        for status in RUN_STATUSES
    ]
    return {"window": window["payload"], "total": total, "items": items}
