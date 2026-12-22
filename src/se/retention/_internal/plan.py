"""Read-only retention scan, protection and dry-run plan (``retention-plan/1``)."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...ops import ops_dir
from .pins import _load_pins, _pinned_run_ids, _protected_run_ids
from .policy import RETENTION_PLAN_SCHEMA_VERSION, RetentionPolicy, iso_utc, parse_now

_TERMINAL = frozenset({"completed", "failed"})


@dataclass(frozen=True)
class RunScan:
    """One direct child directory of ``runs_dir`` as observed (read-only)."""

    run_id: str
    path: Path
    bytes: int
    status: str | None
    sealed_at: str | None
    sealed_dt: datetime | None
    reason: str | None
    needs_human: bool


def is_link(path: Path) -> bool:
    """Return whether *path* is a symlink or a Windows junction (never followed)."""
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction is not None and isjunction(path))


def extended_path(path: str | os.PathLike[str]) -> str:
    """Return a Windows extended-length path (``\\\\?\\``) for deep run trees.

    #158 audit: plain ``os.walk`` / ``shutil.rmtree`` silently under-count and
    at best fail (WinError 145) on payloads beyond MAX_PATH when
    ``LongPathsEnabled=0``.  Enumeration / size / delete therefore use the
    extended-length form on Windows; regular operations keep normal paths.
    """
    text = os.fspath(path)
    if os.name != "nt":
        return text
    absolute = os.path.abspath(text)
    if absolute.startswith("\\\\?\\"):
        return absolute
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def _is_link_str(path: str) -> bool:
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction is not None and isjunction(path))


def dir_size(path: Path) -> int:
    """Best-effort recursive size; uses Windows extended paths for deep trees."""
    total = 0
    root_prefix = extended_path(path)
    try:
        for root, dirs, files in os.walk(root_prefix, followlinks=False):
            dirs[:] = [name for name in dirs if not _is_link_str(os.path.join(root, name))]
            for name in files:
                try:
                    total += os.lstat(os.path.join(root, name)).st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _scan_one(run_id: str, path: Path) -> RunScan:
    size = dir_size(path)
    manifest = _read_json(path / "manifest.json")
    if not isinstance(manifest, Mapping):
        return RunScan(run_id, path, size, None, None, None, "manifest-unreadable", False)
    sealed_raw = manifest.get("sealed_at")
    if sealed_raw is None or sealed_raw == "":
        return RunScan(run_id, path, size, None, None, None, "unsealed", False)
    if not isinstance(sealed_raw, str):
        # #62 gc contract: a non-string sealed_at (int/bool/list/object) is corrupt.
        return RunScan(run_id, path, size, None, None, None, "sealed-at-invalid", False)
    sealed_dt = _parse_ts(sealed_raw)
    if sealed_dt is None:
        return RunScan(run_id, path, size, None, sealed_raw, None, "sealed-at-invalid", False)
    state = _read_json(path / "state.json")
    if not isinstance(state, Mapping):
        return RunScan(run_id, path, size, None, sealed_raw, sealed_dt, "state-unreadable", False)
    status = state.get("status")
    if not isinstance(status, str) or status not in _TERMINAL:
        return RunScan(
            run_id, path, size, None, sealed_raw, sealed_dt, "status-not-terminal", False
        )
    tasks = state.get("tasks")
    needs_human = isinstance(tasks, list) and any(
        isinstance(task, Mapping) and task.get("status") == "NEEDS_HUMAN" for task in tasks
    )
    if needs_human:
        return RunScan(run_id, path, size, status, sealed_raw, sealed_dt, "needs-human", True)
    return RunScan(run_id, path, size, status, sealed_raw, sealed_dt, None, False)


def scan_runs(runs_dir: str | os.PathLike[str]) -> list[RunScan]:
    """Scan the direct child directories of *runs_dir* (never recurses for runs)."""
    root = Path(runs_dir)
    if not root.exists():
        raise FileNotFoundError(f"runs 目录不存在：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"runs 目录不是目录：{root}")
    root = root.resolve()
    scans: list[RunScan] = []
    with os.scandir(root) as iterator:
        entries = sorted(iterator, key=lambda entry: entry.name)
    for entry in entries:
        path = Path(entry.path)
        name = path.name
        if name.startswith("."):
            if not is_link(path) and path.is_dir():
                scans.append(RunScan(name, path, dir_size(path), None, None, None, "hidden", False))
            elif is_link(path) and path.is_dir():
                scans.append(RunScan(name, path, 0, None, None, None, "hidden", False))
            continue
        if is_link(path):
            if path.is_dir():
                scans.append(RunScan(name, path, 0, None, None, None, "symlink", False))
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            is_dir = False
        if not is_dir:
            continue
        scans.append(_scan_one(name, path))
    return scans


def _ttl_days(policy: RetentionPolicy, status: str | None) -> int:
    if status == "failed" and policy.failed_max_age_days > 0:
        return policy.failed_max_age_days
    return policy.max_age_days


def plan_retention(
    runs_dir: str | os.PathLike[str],
    *,
    policy: RetentionPolicy | None = None,
    now: str | datetime | None = None,
    protect: Sequence[str] = (),
) -> dict[str, Any]:
    """Return a deterministic ``retention-plan/1`` report without touching disk."""
    active = policy if policy is not None else RetentionPolicy()
    moment = parse_now(now)
    root = Path(runs_dir).resolve()
    scans = scan_runs(root)
    pins = _load_pins(root)
    run_ids = {item.run_id for item in scans}
    pinned_ids = _pinned_run_ids(pins, run_ids)
    protect_ids = _protected_run_ids(protect, run_ids)
    scanned = len(scans)
    total_bytes = sum(item.bytes for item in scans)

    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    removable: list[RunScan] = []
    for item in scans:
        if item.reason is not None:
            skipped.append({"run_id": item.run_id, "reason": item.reason})
        elif item.run_id in pinned_ids:
            skipped.append({"run_id": item.run_id, "reason": "pinned"})
        elif item.run_id in protect_ids:
            skipped.append({"run_id": item.run_id, "reason": "protected"})
        else:
            removable.append(item)

    def recency(item: RunScan) -> tuple[float, str]:
        stamp = item.sealed_dt.timestamp() if item.sealed_dt is not None else 0.0
        return (stamp, item.run_id)

    removable.sort(key=recency)
    kept_recent: set[str] = set()
    if active.keep_recent > 0:
        kept_recent = {item.run_id for item in removable[-active.keep_recent :]}
    candidates = [item for item in removable if item.run_id not in kept_recent]

    ttl_ids: set[str] = set()
    for item in candidates:
        ttl = _ttl_days(active, item.status)
        if ttl > 0 and item.sealed_dt is not None:
            age_seconds = (moment - item.sealed_dt).total_seconds()
            if age_seconds >= ttl * 86400:
                ttl_ids.add(item.run_id)

    # Cap selection starts from what TTL leaves behind (no over-removal).
    cap_reasons: dict[str, list[str]] = {}
    remaining_runs = scanned - len(ttl_ids)
    remaining_bytes = total_bytes - sum(item.bytes for item in candidates if item.run_id in ttl_ids)
    for item in candidates:
        if item.run_id in ttl_ids:
            continue
        need_runs = active.max_runs > 0 and remaining_runs > active.max_runs
        need_bytes = active.max_bytes > 0 and remaining_bytes > active.max_bytes
        if not (need_runs or need_bytes):
            break
        reasons: list[str] = []
        if need_runs:
            reasons.append("max-runs")
        if need_bytes:
            reasons.append("max-bytes")
        cap_reasons[item.run_id] = reasons
        remaining_runs -= 1
        remaining_bytes -= item.bytes

    # Attribution only: a TTL-selected run that a pure cap simulation (from the
    # full totals, oldest first) would also have selected carries both reasons.
    counterfactual_runs = scanned
    counterfactual_bytes = total_bytes
    for item in candidates:
        need_runs = active.max_runs > 0 and counterfactual_runs > active.max_runs
        need_bytes = active.max_bytes > 0 and counterfactual_bytes > active.max_bytes
        if not (need_runs or need_bytes):
            break
        if item.run_id in ttl_ids:
            extra: list[str] = []
            if need_runs:
                extra.append("max-runs")
            if need_bytes:
                extra.append("max-bytes")
            cap_reasons.setdefault(item.run_id, []).extend(extra)
        counterfactual_runs -= 1
        counterfactual_bytes -= item.bytes

    over_capacity = (active.max_runs > 0 and remaining_runs > active.max_runs) or (
        active.max_bytes > 0 and remaining_bytes > active.max_bytes
    )
    eligible_ids = set(ttl_ids) | set(cap_reasons)
    for item in candidates:
        if item.run_id not in eligible_ids:
            continue
        age = (
            round((moment - item.sealed_dt).total_seconds() / 86400, 2)
            if item.sealed_dt is not None
            else None
        )
        eligible.append(
            {
                "run_id": item.run_id,
                "status": item.status,
                "sealed_at": item.sealed_at,
                "age_days": age,
                "bytes": item.bytes,
                "reasons": (["ttl"] if item.run_id in ttl_ids else [])
                + cap_reasons.get(item.run_id, []),
                "action": "archive" if active.archive else "delete",
            }
        )

    skipped_ids = {entry["run_id"] for entry in skipped}
    for item in removable:
        if item.run_id in eligible_ids or item.run_id in skipped_ids:
            continue
        reason = "retained"
        if item.run_id in kept_recent:
            reason = "kept-recent"
        elif _ttl_days(active, item.status) > 0 and item.sealed_dt is not None:
            age_seconds = (moment - item.sealed_dt).total_seconds()
            if age_seconds < _ttl_days(active, item.status) * 86400:
                reason = "within-ttl"
        skipped.append({"run_id": item.run_id, "reason": reason})
    skipped.sort(key=lambda entry: entry["run_id"])

    eligible_bytes = sum(entry["bytes"] for entry in eligible)
    return {
        "schema_version": RETENTION_PLAN_SCHEMA_VERSION,
        "generated_at": iso_utc(moment),
        "runs_dir": str(root),
        "ops_dir": str(ops_dir(root)),
        "dry_run": True,
        "policy": dataclasses.asdict(active),
        "scanned": scanned,
        "eligible": eligible,
        "skipped": skipped,
        "totals": {
            "runs": scanned,
            "bytes": total_bytes,
            "eligible_runs": len(eligible),
            "eligible_bytes": eligible_bytes,
            "kept_runs": scanned - len(eligible),
            "kept_bytes": total_bytes - eligible_bytes,
            "after_runs": scanned - len(eligible),
            "after_bytes": total_bytes - eligible_bytes,
            "over_capacity": over_capacity,
        },
    }
