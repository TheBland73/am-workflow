"""``se gc`` contract engine: sealed-only whole-run cleanup (#158).

Safety boundary follows ``docs/spec-infra.md`` §1.4: only direct child
directories of ``runs_dir`` are considered, symlinks/junctions are never
followed, unsealed runs are never deleted, and a sealed run whose state is not
terminal is reported as *corrupt* (CLI exit code 1) instead of being deleted.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ...ops import append_audit
from .pins import _load_pins, _pinned_run_ids, _protected_run_ids
from .plan import dir_size, extended_path, is_link, scan_runs
from .policy import iso_utc, parse_now

_DURATION_RE = re.compile(r"^(\d+)([dhm])$")
_UNIT_SECONDS = {"d": 86400, "h": 3600, "m": 60}
#: #62 contract: unreadable manifest/state, invalid sealed_at and a sealed run
#: with a non-terminal status are all "corrupt" (skip + CLI exit 1).
_CORRUPT_REASONS = frozenset(
    {"manifest-unreadable", "sealed-at-invalid", "state-unreadable", "status-not-terminal"}
)
#: Upper bound for ``--older-than`` (100 years): keeps date arithmetic inside
#: ``datetime`` range and turns absurd inputs into a clear ``ValueError``.
MAX_DURATION = timedelta(days=36500)


def parse_duration(value: str | timedelta) -> timedelta:
    """Parse ``<N>d|<N>h|<N>m`` (positive integer) or accept a timedelta."""
    if isinstance(value, timedelta):
        if value <= timedelta(0):
            raise ValueError("older_than 必须大于 0")
        if value > MAX_DURATION:
            raise ValueError(f"older_than 过大（上限 36500d）：{value!r}")
        return value
    if not isinstance(value, str):
        raise ValueError(f"older_than 必须是 <N>d|<N>h|<N>m 字符串或 timedelta，当前为 {value!r}")
    match = _DURATION_RE.fullmatch(value.strip())
    if match is None or int(match.group(1)) <= 0:
        raise ValueError(f"older_than 格式必须是 <正整数>d|<N>h|<N>m，当前为 {value!r}")
    seconds = int(match.group(1)) * _UNIT_SECONDS[match.group(2)]
    if seconds > int(MAX_DURATION.total_seconds()):
        raise ValueError(f"older_than 过大（上限 36500d）：{value!r}")
    return timedelta(seconds=seconds)


def _actor(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"actor 必须是非空字符串，当前为 {value!r}")
    return value.strip()


def gc_runs(
    runs_dir: str | os.PathLike[str],
    *,
    older_than: str | timedelta | None = None,
    all_sealed: bool = False,
    dry_run: bool = True,
    now: str | datetime | None = None,
    protect: Sequence[str] = (),
    actor: str = "cli",
) -> dict[str, Any]:
    """Plan (dry-run) or execute ``se gc`` over sealed, terminal run directories."""
    clean_actor = _actor(actor)
    if type(all_sealed) is not bool:
        raise TypeError(f"all_sealed 必须是布尔值，当前为 {all_sealed!r}")
    if older_than is not None and all_sealed:
        raise ValueError("older_than 与 all_sealed 只能二选一")
    if older_than is None and not all_sealed:
        raise ValueError("必须给出 older_than 或 all_sealed 之一")
    duration = parse_duration(older_than) if older_than is not None else None
    moment = parse_now(now)
    root = Path(runs_dir).resolve()
    scans = scan_runs(root)
    pins = _load_pins(root)
    run_ids = {item.run_id for item in scans}
    pinned_ids = _pinned_run_ids(pins, run_ids)
    protect_ids = _protected_run_ids(protect, run_ids)
    cutoff: datetime | None = None
    if duration is not None:
        try:
            cutoff = moment - duration
        except OverflowError as exc:
            raise ValueError(
                f"older_than 与 now 组合超出可表示时间范围（{duration!r} / {now!r}）"
            ) from exc

    skipped: list[dict[str, str]] = []
    corrupt: list[str] = []
    eligible: list[str] = []
    eligible_info: dict[str, Any] = {}
    for item in scans:
        if item.reason is not None:
            skipped.append({"run_id": item.run_id, "reason": item.reason})
            if item.reason in _CORRUPT_REASONS:
                corrupt.append(item.run_id)
            continue
        if item.run_id in pinned_ids:
            skipped.append({"run_id": item.run_id, "reason": "pinned"})
            continue
        if item.run_id in protect_ids:
            skipped.append({"run_id": item.run_id, "reason": "protected"})
            continue
        if cutoff is not None:
            assert item.sealed_dt is not None
            if item.sealed_dt > cutoff:
                skipped.append({"run_id": item.run_id, "reason": "too-recent"})
                continue
        eligible.append(item.run_id)
        eligible_info[item.run_id] = item

    result: dict[str, Any] = {
        "dry_run": dry_run,
        "runs_dir": str(root),
        "deleted": [],
        "would_delete": list(eligible) if dry_run else [],
        "skipped": skipped,
        "failed": [],
        "corrupt": corrupt,
        "audit_written": False,
        "audit_errors": [],
    }
    if dry_run:
        return result

    stamp = iso_utc(moment)

    def _audit(event: str, run_id: str, details: dict[str, Any]) -> None:
        try:
            append_audit(
                root,
                event=event,
                actor=clean_actor,
                run_id=run_id,
                details=details,
                now=stamp,
            )
        except Exception as exc:  # noqa: BLE001 - recorded in audit_errors, never silent
            result["audit_errors"].append({"run_id": run_id, "event": event, "error": str(exc)})
            return
        result["audit_written"] = True

    for run_id in eligible:
        source = root / run_id
        scan = eligible_info.get(run_id)
        sealed_at = scan.sealed_at if scan is not None else None
        status = scan.status if scan is not None else None
        if source.is_symlink() or is_link(source) or source.parent != root or not source.is_dir():
            error = "run 目录不存在或不是安全的直接子目录"
            result["failed"].append({"run_id": run_id, "error": error})
            _audit(
                "gc.failed",
                run_id,
                {"run_id": run_id, "sealed_at": sealed_at, "status": status, "error": error},
            )
            continue
        item_bytes = 0
        try:
            item_bytes = dir_size(source)
        except OSError:
            item_bytes = 0
        try:
            shutil.rmtree(extended_path(source))
        except Exception as exc:  # noqa: BLE001 - report and continue
            error = f"{type(exc).__name__}: {exc}"
            result["failed"].append({"run_id": run_id, "error": error})
            _audit(
                "gc.failed",
                run_id,
                {"run_id": run_id, "sealed_at": sealed_at, "status": status, "error": error},
            )
            continue
        result["deleted"].append(run_id)
        _audit(
            "gc.delete",
            run_id,
            {
                "run_id": run_id,
                "sealed_at": sealed_at,
                "status": status,
                "bytes": item_bytes,
                "actor": clean_actor,
            },
        )
    return result
