"""Persistent human "keep" marks for retention (#158).

Pins live outside run directories (``<ops_dir>/pins.json``) so a pinned run is
never modified and the mark survives in the governance sidecar.  Any cleanup
(``se retention apply`` / ``se gc``) treats pinned runs as protected.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from ...ops import append_audit, ops_dir, write_json_atomic
from .policy import PINS_SCHEMA_VERSION, iso_utc, parse_now

_MAX_REASON = 200


def pins_path(runs_dir: str | os.PathLike[str]) -> Path:
    """Return ``<ops_dir>/pins.json`` for *runs_dir*."""
    return ops_dir(runs_dir) / "pins.json"


def _validate_run_id(run_id: Any) -> str:
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError(f"run_id 必须是非空字符串，当前为 {run_id!r}")
    if run_id in {".", ".."} or "/" in run_id or "\\" in run_id or run_id.startswith("."):
        raise ValueError(f"run_id 不能包含路径分隔符或 ..，当前为 {run_id!r}")
    if run_id != run_id.strip() or len(run_id) > 200:
        raise ValueError(f"run_id 非法：{run_id!r}")
    return run_id


def _run_directory(runs_dir: str | os.PathLike[str], run_id: str) -> Path:
    """Return the direct child run directory for a validated *run_id*."""
    root = Path(runs_dir).resolve()
    candidate = root / run_id
    isjunction = getattr(os.path, "isjunction", None)
    if candidate.is_symlink() or (isjunction is not None and isjunction(candidate)):
        raise ValueError(f"run_id 指向 symlink/junction，拒绝操作：{run_id!r}")
    return candidate


def _canonical_child_name(directory: Path, run_id: str, *, missing: str = "run 不存在") -> str:
    """Resolve *run_id* to the canonical on-disk child directory name.

    Windows is case-insensitive and ignores trailing dots/spaces, so a
    ``pin_run("RUN1")`` would otherwise write a pins key that never matches the
    real directory name (``run1``) in ``plan_retention`` / ``gc_runs`` — the
    pin would be reported as success but the run would still be deleted.
    Canonicalise from ``os.scandir`` (exact name first; on Windows a unique
    case-folded / trailing-dot-stripped match) and always store/compare the
    real directory name.  Symlink/junction children are not eligible.
    """
    validated = _validate_run_id(run_id)
    try:
        with os.scandir(directory) as iterator:
            names = sorted(entry.name for entry in iterator if entry.is_dir(follow_symlinks=False))
    except FileNotFoundError:
        raise FileNotFoundError(f"{missing}：{validated}") from None
    if validated in names:
        return validated
    if os.name == "nt":
        probe = validated.rstrip(" .").casefold()
        matches = [name for name in names if name.rstrip(" .").casefold() == probe]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"run_id 别名匹配到多个 run：{run_id!r} → {matches!r}")
    raise FileNotFoundError(f"{missing}：{validated}")


def _pinned_run_ids(pins: Mapping[str, Any], run_ids: set[str]) -> set[str]:
    """Return run ids protected by *pins* (tolerating legacy mis-cased keys)."""
    protected = {run_id for run_id in run_ids if run_id in pins}
    if os.name == "nt":
        folded = {key.rstrip(" .").casefold() for key in pins}
        protected |= {run_id for run_id in run_ids if run_id.rstrip(" .").casefold() in folded}
    return protected


def _protected_run_ids(protect: Any, run_ids: set[str]) -> set[str]:
    """Return run ids covered by a caller ``protect`` sequence (Windows aliases ok)."""
    wanted = {str(item) for item in protect}
    protected = {run_id for run_id in run_ids if run_id in wanted}
    if os.name == "nt":
        folded = {value.rstrip(" .").casefold() for value in wanted}
        protected |= {run_id for run_id in run_ids if run_id.rstrip(" .").casefold() in folded}
    return protected


def _load_pins(runs_dir: str | os.PathLike[str]) -> dict[str, dict[str, Any]]:
    """Read and validate ``pins.json``; a corrupt file is a hard error (fail-safe)."""
    path = pins_path(runs_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"pins.json 损坏，拒绝继续清理：{exc}") from exc
    if not isinstance(payload, Mapping) or payload.get("schema_version") != PINS_SCHEMA_VERSION:
        raise ValueError("pins.json 结构非法（schema_version 必须为 ops-pins/1）")
    entries = payload.get("pins")
    if not isinstance(entries, Mapping):
        raise ValueError("pins.json 结构非法（pins 必须是对象）")
    clean: dict[str, dict[str, Any]] = {}
    for run_id, entry in entries.items():
        if not isinstance(run_id, str) or not isinstance(entry, Mapping):
            raise ValueError("pins.json 结构非法（条目必须是对象）")
        pinned_at = entry.get("pinned_at")
        reason = entry.get("reason")
        if not isinstance(pinned_at, str) or not pinned_at.strip():
            raise ValueError(f"pins.json 条目 {run_id!r} 缺 pinned_at")
        if reason is not None and not isinstance(reason, str):
            raise ValueError(f"pins.json 条目 {run_id!r} 的 reason 非法")
        clean[run_id] = {"reason": reason, "pinned_at": pinned_at}
    return dict(sorted(clean.items()))


def _save_pins(runs_dir: str | os.PathLike[str], pins: Mapping[str, Mapping[str, Any]]) -> None:
    write_json_atomic(
        pins_path(runs_dir),
        {
            "schema_version": PINS_SCHEMA_VERSION,
            "pins": {key: dict(value) for key, value in sorted(pins.items())},
        },
    )


def list_pins(runs_dir: str | os.PathLike[str]) -> dict[str, dict[str, Any]]:
    """Return ``{run_id: {reason, pinned_at}}`` sorted by run id (missing → {})."""
    return {key: dict(value) for key, value in _load_pins(runs_dir).items()}


def _now_iso(now: str | datetime | None) -> str:
    return iso_utc(parse_now(now))


def pin_run(
    runs_dir: str | os.PathLike[str],
    run_id: str,
    *,
    reason: str | None = None,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Persist a human keep-mark for an existing direct child run directory."""
    validated = _validate_run_id(run_id)
    if reason is not None:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("pin reason 必须是非空字符串或 None")
        reason = reason.strip()
        if len(reason) > _MAX_REASON:
            raise ValueError(f"pin reason 不能超过 {_MAX_REASON} 字符")
    # Preserve the historical ValueError for a symlink/junction named exactly
    # as *run_id* before canonicalisation (aliases are not resolved for links).
    _run_directory(runs_dir, validated)
    canonical = _canonical_child_name(Path(runs_dir).resolve(), validated, missing="run 不存在")
    target = _run_directory(runs_dir, canonical)
    if not target.is_dir():
        raise FileNotFoundError(f"run 不存在：{validated}")
    pins = _load_pins(runs_dir)
    existing = pins.get(canonical)
    pinned_at = existing["pinned_at"] if existing is not None else _now_iso(now)
    if existing is not None and reason is None:
        reason = existing.get("reason")
    pins[canonical] = {"reason": reason, "pinned_at": pinned_at}
    _save_pins(runs_dir, pins)
    append_audit(
        runs_dir,
        event="retention.pin",
        actor="cli",
        run_id=canonical,
        details={"run_id": canonical, "reason": reason},
        now=now,
    )
    return {"run_id": canonical, "reason": reason, "pinned_at": pinned_at}


def unpin_run(runs_dir: str | os.PathLike[str], run_id: str) -> bool:
    """Remove a keep-mark; returns whether a mark existed (audits only removals)."""
    validated = _validate_run_id(run_id)
    pins = _load_pins(runs_dir)
    key = validated
    if key not in pins:
        try:
            key = _canonical_child_name(Path(runs_dir).resolve(), validated, missing="run 不存在")
        except FileNotFoundError:
            key = validated
        if key not in pins and os.name == "nt":
            folded = validated.rstrip(" .").casefold()
            matches = [name for name in pins if name.rstrip(" .").casefold() == folded]
            if len(matches) == 1:
                key = matches[0]
    if key not in pins:
        return False
    del pins[key]
    _save_pins(runs_dir, pins)
    append_audit(
        runs_dir,
        event="retention.unpin",
        actor="cli",
        run_id=key,
        details={"run_id": key},
    )
    return True
