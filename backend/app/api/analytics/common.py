"""分析 API 的公共底座：router、窗口与限额参数、状态取值、说明文案。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["analytics"])


ALLOWED_DAYS = (7, 30, 90)


MAX_SPAN_DAYS = 366


MAX_LIMIT = 100


DEFAULT_LIMIT = 10


RUN_STATUSES = (
    "created", "running", "paused", "waiting_human", "finished", "failed", "stopped",
)


SUCCESS_STATUS = "finished"


FAILED_STATUS = "failed"


COST_NOTE = "按 model_entries.price_in / price_out（每百万 token）估算，仅统计已记录模型的 attempt"


COST_MISSING_NOTE = "尚未配置模型单价，暂无成本数据"


def _parse_dt(raw: str, *, name: str) -> tuple[datetime, bool]:
    """解析 ISO 日期或时间；返回 (naive UTC, 是否只给了日期)。

    SQLite 里 `DateTime(timezone=True)` 实际按 naive UTC 字符串存（`utcnow()` 写的是
    UTC），所以边界统一换成 naive UTC，避免 aware/naive 混比。
    """
    text = (raw or "").strip()
    if not text:
        raise HTTPException(400, f"{name} 不能为空")
    date_only = len(text) == 10
    try:
        if date_only:
            value = datetime.strptime(text, "%Y-%m-%d")
        else:
            value = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise HTTPException(400, f"{name} 不是合法的 ISO 日期或时间：{raw}") from None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value, date_only


def _window(days: int, start: str | None, end: str | None) -> dict:
    """解析统计时间窗。非法参数一律 400，不做静默纠正。"""
    if not isinstance(days, int) or isinstance(days, bool) or days not in ALLOWED_DAYS:
        raise HTTPException(400, f"days 只支持 {list(ALLOWED_DAYS)}，收到 {days!r}")
    if (start is None) != (end is None):
        raise HTTPException(400, "start 与 end 必须同时提供")

    if start is not None and end is not None:
        begin, _ = _parse_dt(start, name="start")
        finish, finish_is_date = _parse_dt(end, name="end")
        end_exclusive = finish + timedelta(days=1) if finish_is_date else finish
        if end_exclusive <= begin:
            raise HTTPException(400, "时间范围不合法：end 必须晚于 start")
    else:
        today = datetime.now(timezone.utc).replace(tzinfo=None).date()
        begin = datetime.combine(today - timedelta(days=days - 1), datetime.min.time())
        end_exclusive = datetime.combine(today + timedelta(days=1), datetime.min.time())

    last_day = (end_exclusive - timedelta(microseconds=1)).date()
    span = (last_day - begin.date()).days + 1
    if span > MAX_SPAN_DAYS:
        raise HTTPException(400, f"时间范围过大，最多 {MAX_SPAN_DAYS} 天（当前 {span} 天）")
    return {
        "days": span,
        "start": begin,
        "end": end_exclusive,
        "start_date": begin.date(),
        "end_date": last_day,
        "payload": {
            "days": span,
            "start": f"{begin.isoformat()}Z",
            "end": f"{end_exclusive.isoformat()}Z",
            "start_date": begin.date().isoformat(),
            "end_date": last_day.isoformat(),
            "basis": "created_at",
            "timezone": "UTC",
        },
    }


def _limit(value: int, *, default: int = DEFAULT_LIMIT) -> int:
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool):
        raise HTTPException(400, "limit 必须是整数")
    if value < 1 or value > MAX_LIMIT:
        raise HTTPException(400, f"limit 取值范围 1..{MAX_LIMIT}，收到 {value}")
    return value


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _ms(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None:
        return None
    return max(0, int((end - start).total_seconds() * 1000))
