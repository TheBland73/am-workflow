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
from .pins import _load_pins
from .plan import dir_size, is_link, scan_runs
from .policy import iso_utc, parse_now

_DURATION_RE = re.compile(r"^(\d+)([dhm])$")
_UNIT_SECONDS = {"d": 86400, "h": 3600, "m": 60}


def parse_duration(value: str | timedelta) -> timedelta:
    """Parse ``<N>d|<N>h|<N>m`` (positive integer) or accept a timedelta."""
    if isinstance(value, timedelta):
        if value.total_seconds() <= 0:
            raise ValueError("older_than 必须大于 0")
        return value
    if not isinstance(value, str):
        raise ValueError(f"older_than 必须是 <N>d|<N>h|<N>m 字符串或 timedelta，当前为 {value!r}")
    match = _DURATION_RE.fullmatch(value.strip())
    if match is None or int(match.group(1)) <= 0:
        raise ValueError(f"older_than 格式必须是 <正整数>d|<N>h|<N>m，当前为 {value!r}")
    return timedelta(seconds=int(match.group(1)) * _UNIT_SECONDS[match.group(2)])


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
    protect_ids = {str(item) for item in protect}
    cutoff = moment - duration if duration is not None else None

    skipped: list[dict[str, str]] = []
    corrupt: list[str] = []
    eligible: list[str] = []
    eligible_info: dict[str, Any] = {}
    for item in scans:
        if item.reason is not None:
            skipped.append({"run_id": item.run_id, "reason": item.reason})
            if item.reason == "status-not-terminal":
                corrupt.append(item.run_id)
            continue
        if item.run_id in pins:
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
    }
    if dry_run:
        return result

    stamp = iso_utc(moment)
    for run_id in eligible:
        source = root / run_id
        if source.is_symlink() or is_link(source) or source.parent != root or not source.is_dir():
            result["failed"].append(
                {"run_id": run_id, "error": "run 目录不存在或不是安全的直接子目录"}
            )
            continue
        item_bytes = 0
        try:
            item_bytes = dir_size(source)
        except OSError:
            item_bytes = 0
        scan = eligible_info.get(run_id)
        sealed_at = scan.sealed_at if scan is not None else None
        status = scan.status if scan is not None else None
        try:
            shutil.rmtree(source)
        except Exception as exc:  # noqa: BLE001 - report and continue
            result["failed"].append({"run_id": run_id, "error": f"{type(exc).__name__}: {exc}"})
            try:
                append_audit(
                    root,
                    event="gc.failed",
                    actor=clean_actor,
                    run_id=run_id,
                    details={
                        "run_id": run_id,
                        "sealed_at": sealed_at,
                        "status": status,
                        "error": str(exc),
                    },
                    now=stamp,
                )
                result["audit_written"] = True
            except Exception:  # noqa: BLE001
                pass
            continue
        result["deleted"].append(run_id)
        try:
            append_audit(
                root,
                event="gc.delete",
                actor=clean_actor,
                run_id=run_id,
                details={
                    "run_id": run_id,
                    "sealed_at": sealed_at,
                    "status": status,
                    "bytes": item_bytes,
                    "actor": clean_actor,
                },
                now=stamp,
            )
            result["audit_written"] = True
        except Exception:  # noqa: BLE001 - deletion happened; report failure in audit list
            result.setdefault("audit_errors", []).append({"run_id": run_id, "event": "gc.delete"})
    return result
