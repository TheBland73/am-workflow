"""Usage retention: prune expired usage sidecar files of sealed runs (#157 / D-130).

Scope is deliberately narrow (and documented in ``docs/usage-observability.md``):
only the two usage sidecars (``usage.jsonl`` / ``usage.json``) of an *already
sealed* run are ever removed.  A run's state, events, artifacts, logs, manifest
and graph are never touched; unsealed runs are always skipped.  The default is
a dry-run — ``apply=True`` is required to delete anything.  Broader run
retention/cleanup belongs to issue #158.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .query import _manifest_retention_days
from .contract import MAX_RETENTION_DAYS
from .summary import load_usage, load_usage_summary

_USAGE_FILES = ("usage.jsonl", "usage.json")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _run_expiry(run_dir: Path, override_days: int | None) -> tuple[int, datetime | None]:
    """Return ``(retention_days, expires_at)`` for one run's usage files."""
    summary = load_usage_summary(run_dir)
    records = load_usage(run_dir)
    days = override_days
    if days is None and summary is not None:
        candidate = summary.get("retention", {}).get("days")
        if type(candidate) is int and candidate >= 1:
            days = candidate
    if days is None:
        days = _manifest_retention_days(run_dir) or 30
    latest: datetime | None = None
    for record in records:
        moment = _parse_iso(record.get("recorded_at"))
        if moment is not None and (latest is None or moment > latest):
            latest = moment
    if latest is not None:
        try:
            return days, latest + timedelta(days=days)
        except OverflowError:
            return days, None
    if summary is not None:
        old_expiry = _parse_iso(summary.get("retention", {}).get("expires_at"))
        old_days = summary.get("retention", {}).get("days")
        if (
            override_days is not None
            and old_expiry is not None
            and type(old_days) is int
            and old_days >= 1
        ):
            # Summary-only run (ledger missing): shift the recorded expiry by
            # the --days override so a shorter/longer window still applies.
            try:
                return days, old_expiry + timedelta(days=override_days - old_days)
            except OverflowError:
                return days, None
        return days, old_expiry
    return days, None


def prune_usage(
    runs_dir: str | Path,
    *,
    retention_days: int | None = None,
    now: str | datetime | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Prune expired usage sidecars; dry-run unless ``apply=True``.

    Returns a report ``{dry_run, scanned, eligible, removed, skipped,
    retention_days}``.  ``eligible`` lists run names whose usage files are
    expired (and would be / were removed); ``removed`` lists names actually
    deleted (always empty in dry-run); ``skipped`` entries are ``{run, reason}``
    with reason one of ``manifest-unreadable`` / ``unsealed`` / ``no-usage`` /
    ``no-timestamp`` / ``not-expired`` / ``delete-failed``.
    """
    if retention_days is not None and (
        type(retention_days) is not int or not 1 <= retention_days <= MAX_RETENTION_DAYS
    ):
        raise ValueError(
            f"retention_days 必须是 1..{MAX_RETENTION_DAYS} 的整数，当前为 {retention_days!r}"
        )
    runs_path = Path(runs_dir)
    if not runs_path.is_dir():
        raise FileNotFoundError(f"runs 目录不存在：{runs_path}")
    if now is None:
        now_dt = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        now_dt = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        now_dt = now_dt.astimezone(timezone.utc)
    else:
        parsed = _parse_iso(now)
        if parsed is None:
            raise ValueError(f"now 必须是 ISO-8601 时间，当前为 {now!r}")
        now_dt = parsed

    scanned = 0
    eligible: list[str] = []
    removed: list[str] = []
    skipped: list[dict[str, str]] = []
    for child in sorted(runs_path.iterdir(), key=lambda item: item.name):
        # Never follow a symlink/junction out of the runs root (it could point
        # at an unrelated directory whose usage files must not be touched).
        if child.is_symlink() or child.is_junction():
            continue
        if not child.is_dir() or not (child / "manifest.json").is_file():
            continue
        scanned += 1
        try:
            manifest = json.loads((child / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            skipped.append({"run": child.name, "reason": "manifest-unreadable"})
            continue
        if not isinstance(manifest, Mapping):
            skipped.append({"run": child.name, "reason": "manifest-unreadable"})
            continue
        sealed = manifest.get("sealed_at")
        if not isinstance(sealed, str) or not sealed.strip():
            skipped.append({"run": child.name, "reason": "unsealed"})
            continue
        if not any((child / name).is_file() for name in _USAGE_FILES):
            skipped.append({"run": child.name, "reason": "no-usage"})
            continue
        _, expires_at = _run_expiry(child, retention_days)
        if expires_at is None:
            skipped.append({"run": child.name, "reason": "no-timestamp"})
            continue
        if expires_at >= now_dt:
            skipped.append({"run": child.name, "reason": "not-expired"})
            continue
        eligible.append(child.name)
        if not apply:
            continue
        try:
            for name in _USAGE_FILES:
                target = child / name
                if target.exists():
                    target.unlink()
        except OSError:
            skipped.append({"run": child.name, "reason": "delete-failed"})
            continue
        removed.append(child.name)

    return {
        "dry_run": not apply,
        "scanned": scanned,
        "eligible": eligible,
        "removed": removed,
        "skipped": skipped,
        "retention_days": retention_days,
    }


__all__ = ["prune_usage"]
