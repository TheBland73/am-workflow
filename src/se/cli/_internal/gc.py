"""``se gc`` cleanup implementation (spec-infra §1.4)."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from se.config import load_config

_DURATION = re.compile(r"^([1-9][0-9]*)([dhm])$")


def duration_arg(raw: str) -> timedelta:
    match = _DURATION.fullmatch(raw)
    if match is None:
        raise argparse.ArgumentTypeError(f"非法 --older-than 时长：{raw!r}（需 <正整数><d|h|m>）")
    number = int(match.group(1))
    unit = match.group(2)
    if unit == "d":
        return timedelta(days=number)
    if unit == "h":
        return timedelta(hours=number)
    return timedelta(minutes=number)


def _add_dotdot_guard(raw: str) -> None:
    parts = raw.replace("\\", "/").split("/")
    if ".." in parts:
        raise ValueError(f"--runs-dir 不得包含 '..'：{raw!r}")


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction(path)) if isjunction is not None else False


def _remove_link(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)


def _safe_rmtree(path: Path) -> None:
    if _is_link(path):
        _remove_link(path)
        return
    if not path.is_dir():
        os.unlink(path)
        return
    with os.scandir(path) as iterator:
        children = list(iterator)
    for child in children:
        child_path = Path(child.path)
        if _is_link(child_path):
            _remove_link(child_path)
        elif child.is_dir(follow_symlinks=False):
            _safe_rmtree(child_path)
        else:
            os.unlink(child_path)
    os.rmdir(path)


def _parse_iso(value: str) -> datetime:
    text = value.strip()
    if not text or text != value:
        raise ValueError(f"非法 sealed_at：{value!r}")
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    parsed = datetime.fromisoformat(candidate)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取 {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 必须是 JSON 对象")
    return value


def _classify(run_dir: Path, cutoff: datetime | None) -> tuple[str, str]:
    """Return ``("delete", "")``, ``("skip", reason)`` or ``("corrupt", reason)``."""
    try:
        manifest = _read_json(run_dir / "manifest.json")
    except ValueError as exc:
        return "corrupt", str(exc)
    sealed_raw = manifest.get("sealed_at")
    if sealed_raw is not None and not isinstance(sealed_raw, str):
        return "corrupt", "manifest.sealed_at 必须是字符串或 null"
    try:
        state = _read_json(run_dir / "state.json")
    except ValueError as exc:
        return "corrupt", str(exc)
    if not sealed_raw:
        return "skip", "not sealed"
    try:
        sealed_at = _parse_iso(sealed_raw)
    except ValueError as exc:
        return "corrupt", f"非法 sealed_at: {exc}"
    status = state.get("status")
    if not isinstance(status, str) or status not in {"completed", "failed"}:
        return "corrupt", f"sealed run has nonterminal status: {status!r}"
    if cutoff is not None and not sealed_at < cutoff:
        return "skip", "not old enough"
    return "delete", ""


def _emit_report(
    *,
    as_json: bool,
    preview: bool,
    deleted: list[str],
    skipped: list[dict[str, str]],
) -> None:
    if as_json:
        payload = {"dry_run": preview, "deleted": deleted, "skipped": skipped}
        print(json.dumps(payload, ensure_ascii=True, sort_keys=True))
        return
    for run_id in deleted:
        print(f"{'would delete' if preview else 'deleted'} {run_id}")
    for item in skipped:
        print(f"skip {item['run_id']}: {item['reason']}")


def run_gc(args: argparse.Namespace) -> int:
    raw_runs_dir = args.runs_dir
    if raw_runs_dir is None:
        runs_dir = Path(load_config().paths.runs_dir)
    else:
        _add_dotdot_guard(raw_runs_dir)
        runs_dir = Path(raw_runs_dir)
    if runs_dir.exists() and not runs_dir.is_dir():
        raise NotADirectoryError(f"runs-dir 不是目录：{runs_dir}")
    cutoff: datetime | None = None
    if args.older_than is not None:
        cutoff = datetime.now(timezone.utc) - args.older_than
    preview = bool(args.dry_run) or not bool(args.yes)
    skipped: list[dict[str, str]] = []
    deleted: list[str] = []
    corrupt = False
    if runs_dir.is_dir():
        for entry in sorted(runs_dir.iterdir(), key=lambda p: p.name):
            if _is_link(entry):
                skipped.append({"run_id": entry.name, "reason": "symlink/junction"})
                continue
            if not entry.is_dir():
                continue
            state, reason = _classify(entry, cutoff)
            if state == "corrupt":
                corrupt = True
                skipped.append({"run_id": entry.name, "reason": f"corrupt: {reason}"})
            elif state == "skip":
                skipped.append({"run_id": entry.name, "reason": reason})
            elif preview:
                deleted.append(entry.name)
            else:
                try:
                    _safe_rmtree(entry)
                except OSError as exc:
                    corrupt = True
                    skipped.append({"run_id": entry.name, "reason": f"delete failed: {exc}"})
                else:
                    deleted.append(entry.name)
    _emit_report(as_json=bool(args.json), preview=preview, deleted=deleted, skipped=skipped)
    if corrupt:
        return 1
    if preview and not args.dry_run:
        return 2
    return 0
