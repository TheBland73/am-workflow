"""Global operations audit for governance actions (#158).

The per-run ``events.jsonl`` is sealed with its run and its 20-event table is a
frozen UI contract.  Retention / budget actions are **global** operations, so
they write a separate, append-only audit log next to the runs directory::

    <runs_dir parent>/.se/audit.jsonl

Public API (package root only): :func:`ops_dir`, :func:`audit_path`,
:func:`append_audit`, :func:`read_audit`, :func:`write_json_atomic` and
``AUDIT_SCHEMA_VERSION``.  Nothing here writes inside ``runs/<run-id>/``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AUDIT_SCHEMA_VERSION = "ops-audit/1"

_EVENT_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")


def ops_dir(runs_dir: str | os.PathLike[str]) -> Path:
    """Return the governance sidecar root for *runs_dir* (``<parent>/.se``)."""
    return Path(runs_dir).resolve().parent / ".se"


def audit_path(runs_dir: str | os.PathLike[str]) -> Path:
    """Return ``<ops_dir>/audit.jsonl`` for *runs_dir*."""
    return ops_dir(runs_dir) / "audit.jsonl"


def write_json_atomic(path: str | os.PathLike[str], payload: Any) -> None:
    """Write *payload* as UTF-8 JSON via same-directory temp + fsync + replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _iso_utc(now: str | datetime | None) -> str:
    """Normalise ``now`` (None / ISO string / datetime) to a UTC ISO-8601 string."""
    if now is None:
        moment = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        moment = moment.astimezone(timezone.utc)
    elif isinstance(now, str):
        text = now.strip()
        if not text:
            raise ValueError("now 不能为空字符串")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"now 必须是 ISO-8601 时间，当前为 {now!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        moment = parsed.astimezone(timezone.utc)
    else:
        raise TypeError(f"now 必须是 ISO 字符串或 datetime，当前为 {type(now).__name__}")
    return moment.isoformat().replace("+00:00", "Z")


def _next_seq(path: Path) -> int:
    highest = 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return 1
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if _valid_audit_row(row) and row["seq"] > highest:
            highest = row["seq"]
    return highest + 1


def _valid_audit_row(row: Any) -> bool:
    """A valid audit line carries an integer ``seq`` and a non-empty ``event``."""
    return (
        isinstance(row, Mapping)
        and type(row.get("seq")) is int
        and row["seq"] >= 1
        and isinstance(row.get("event"), str)
        and bool(row["event"])
    )


def append_audit(
    runs_dir: str | os.PathLike[str],
    *,
    event: str,
    actor: str,
    run_id: str | None = None,
    details: Mapping[str, Any] | None = None,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Append one audit event to ``<ops_dir>/audit.jsonl`` (``.se/audit.jsonl``) and return the record.

    ``seq`` continues from the highest valid existing line (bad lines are
    ignored and never rewritten).  ``ts`` is normalised to UTC ISO-8601.
    """
    if not isinstance(event, str) or _EVENT_RE.fullmatch(event) is None:
        raise ValueError(f"audit event 必须匹配 ^[a-z][a-z0-9_.-]*$，当前为 {event!r}")
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError(f"audit actor 必须是非空字符串，当前为 {actor!r}")
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise ValueError(f"audit run_id 必须为 None 或非空字符串，当前为 {run_id!r}")
    if details is not None and not isinstance(details, Mapping):
        raise TypeError(f"audit details 必须是 mapping 或 None，当前为 {type(details).__name__}")
    clean_details: dict[str, Any] = {}
    if details is not None:
        try:
            json.dumps(details, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise TypeError(f"audit details 必须可 JSON 序列化：{exc}") from exc
        clean_details = json.loads(json.dumps(details, ensure_ascii=False, allow_nan=False))
    path = audit_path(runs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": AUDIT_SCHEMA_VERSION,
        "seq": _next_seq(path),
        "ts": _iso_utc(now),
        "event": event,
        "actor": actor,
        "run_id": run_id,
        "details": clean_details,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    return record


def read_audit(
    runs_dir: str | os.PathLike[str], *, limit: int | None = None
) -> list[dict[str, Any]]:
    """Read valid audit records in ascending ``seq`` order; malformed lines skip."""
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError(f"limit 必须是正整数或 None，当前为 {limit!r}")
    path = audit_path(runs_dir)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not _valid_audit_row(row):
            continue
        rows.append(dict(row))
    rows.sort(key=lambda item: item["seq"])
    if limit is not None:
        return rows[-limit:]
    return rows


__all__ = [
    "AUDIT_SCHEMA_VERSION",
    "append_audit",
    "audit_path",
    "ops_dir",
    "read_audit",
    "write_json_atomic",
]
