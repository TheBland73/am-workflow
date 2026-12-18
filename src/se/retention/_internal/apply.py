"""Retention execution: whole-run delete/archive, restore and audit (#158)."""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ...ops import append_audit, ops_dir
from .pins import _canonical_child_name, _validate_run_id
from .plan import extended_path, is_link, plan_retention
from .policy import RetentionPolicy, iso_utc, parse_now


def archive_root(runs_dir: str | os.PathLike[str]) -> Path:
    """Return ``<ops_dir>/archive`` where archived run directories live."""
    return ops_dir(runs_dir) / "archive"


def _actor(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"actor 必须是非空字符串，当前为 {value!r}")
    return value.strip()


def _move_directory(source: Path, destination: Path) -> None:
    """Move a directory atomically when possible (same volume), else copy+delete."""
    try:
        os.replace(extended_path(source), extended_path(destination))
    except OSError:
        shutil.move(extended_path(source), extended_path(destination))


def apply_retention(
    runs_dir: str | os.PathLike[str],
    *,
    policy: RetentionPolicy | None = None,
    now: str | datetime | None = None,
    dry_run: bool = True,
    protect: tuple[str, ...] | list[str] = (),
    actor: str = "cli",
) -> dict[str, Any]:
    """Execute (or dry-run) a retention plan; returns the plan report + results.

    ``dry_run=True`` is strictly read-only and equivalent to :func:`plan_retention`.
    ``dry_run=False`` removes/archives each eligible run directory; a per-run
    failure is recorded in ``failed`` and the remaining items continue.  Every
    success / failure appends one record to the operations audit log.
    """
    clean_actor = _actor(actor)
    plan = plan_retention(runs_dir, policy=policy, now=now, protect=protect)
    if dry_run:
        return plan
    root = Path(runs_dir).resolve()
    ops = ops_dir(root)
    archive = ops / "archive"
    result: dict[str, Any] = dict(plan)
    result["dry_run"] = False
    result["deleted"] = []
    result["archived"] = []
    result["failed"] = []
    result["audit_written"] = False
    result["audit_errors"] = []
    stamp = plan["generated_at"]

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
        except Exception as exc:  # noqa: BLE001 - audit failures are reported, not fatal
            result["audit_errors"].append({"run_id": run_id, "event": event, "error": str(exc)})
            return
        result["audit_written"] = True

    for entry in plan["eligible"]:
        run_id = str(entry["run_id"])
        action = str(entry["action"])
        source = root / run_id
        base_details = {
            "run_id": run_id,
            "bytes": entry.get("bytes"),
            "status": entry.get("status"),
            "sealed_at": entry.get("sealed_at"),
            "reasons": entry.get("reasons"),
            "actor": clean_actor,
        }
        if source.is_symlink() or is_link(source) or source.parent != root or not source.is_dir():
            error = "run 目录不存在或不是安全的直接子目录"
            result["failed"].append({"run_id": run_id, "error": error})
            _audit("retention.failed", run_id, {**base_details, "error": error})
            continue
        try:
            if action == "archive":
                archive.mkdir(parents=True, exist_ok=True)
                destination = archive / run_id
                if destination.exists() or destination.is_symlink():
                    raise FileExistsError(f"归档目标已存在：{destination}")
                _move_directory(source, destination)
                result["archived"].append(run_id)
                _audit(
                    "retention.archive", run_id, {**base_details, "archive_path": str(destination)}
                )
            else:
                shutil.rmtree(extended_path(source))
                result["deleted"].append(run_id)
                _audit("retention.delete", run_id, base_details)
        except Exception as exc:  # noqa: BLE001 - one failing run must not stop the rest
            result["failed"].append({"run_id": run_id, "error": f"{type(exc).__name__}: {exc}"})
            _audit("retention.failed", run_id, {**base_details, "error": str(exc)})

    return result


def restore_archive(runs_dir: str | os.PathLike[str], run_id: str) -> dict[str, Any]:
    """Move an archived run directory back under ``runs_dir`` (never overwrites)."""
    validated = _validate_run_id(run_id)
    root = Path(runs_dir).resolve()
    archive = archive_root(root)
    try:
        canonical = _canonical_child_name(archive, validated, missing="归档不存在")
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"归档不存在：{validated}") from exc
    source = archive / canonical
    if is_link(source) or not source.is_dir():
        raise FileNotFoundError(f"归档不存在：{validated}")
    destination = root / canonical
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"目标 run 已存在，拒绝覆盖：{canonical}")
    _move_directory(source, destination)
    stamp = iso_utc(parse_now(None))
    append_audit(
        root,
        event="retention.restore",
        actor="cli",
        run_id=canonical,
        details={
            "run_id": canonical,
            "source": str(source),
            "destination": str(destination),
        },
        now=stamp,
    )
    return {"run_id": canonical, "restored": True, "destination": str(destination)}
