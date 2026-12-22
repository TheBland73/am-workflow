"""Retention policy model and shared version constants (#158)."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone

RETENTION_PLAN_SCHEMA_VERSION = "retention-plan/1"
PINS_SCHEMA_VERSION = "ops-pins/1"


@dataclasses.dataclass(frozen=True, slots=True)
class RetentionPolicy:
    """Configurable retention policy for ``runs/<run-id>`` directories.

    Every numeric rule defaults to ``0`` (disabled) and ``enabled`` defaults to
    ``False``: an unconfigured installation never cleans anything.  ``enabled``
    only gates the automatic hook at the end of ``se.run``; explicit CLI
    ``se retention plan/apply`` and ``se gc`` always evaluate their policy.
    """

    enabled: bool = False
    max_age_days: int = 0
    failed_max_age_days: int = 0
    max_runs: int = 0
    max_bytes: int = 0
    keep_recent: int = 0
    archive: bool = False


def parse_now(now: str | datetime | None) -> datetime:
    """Normalise None / ISO string / datetime to an aware UTC datetime."""
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)
    if isinstance(now, str):
        text = now.strip()
        if not text:
            raise ValueError("now 不能为空字符串")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"now 必须是 ISO-8601 时间，当前为 {now!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    raise TypeError(f"now 必须是 ISO 字符串或 datetime，当前为 {type(now).__name__}")


def iso_utc(moment: datetime) -> str:
    """Format an aware datetime as UTC ISO-8601 with a ``Z`` suffix."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
