"""Changelog domain package (G-63, D-068); public API is ``ChangelogWriter``."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

_SECTION_ORDER = ("Added", "Changed", "Fixed", "Removed")
_CHANGE_TYPE_SECTIONS = {
    "feature": "Added",
    "improvement": "Changed",
    "fix": "Fixed",
    "removal": "Removed",
}
_FILE_CHANGE_SECTIONS = {"created": "Added", "modified": "Changed", "deleted": "Removed"}
_TASK_TITLE_LINE = re.compile(r"^\s*-\s*\[[ xX]\]\s+(?P<id>\S+)\s+(?P<title>.+?)\s*<!--.*?-->\s*$")


def _one_line(value: object) -> str:
    """Return display-safe single-line text (missing or non-string values are empty)."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def _section(entry: dict[str, Any]) -> str:
    """Prefer explicit task metadata; infer conservatively from legacy records (D-119)."""
    change_type = entry.get("change_type")
    if isinstance(change_type, str) and change_type in _CHANGE_TYPE_SECTIONS:
        return _CHANGE_TYPE_SECTIONS[change_type]
    if _one_line(entry.get("status")).upper() == "FIXED":
        return "Fixed"
    changes = [item.get("change") for item in entry.get("files_modified", [])]
    if any(change == "created" for change in changes):
        return "Added"
    if changes and all(change == "deleted" for change in changes):
        return "Removed"
    return "Changed"


def _legacy_titles(artifacts: Path) -> dict[str, str]:
    """Read frozen task titles only for legacy records that predate ``title`` in ndjson."""
    try:
        text = (artifacts / "task.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    titles: dict[str, str] = {}
    for line in text.splitlines():
        match = _TASK_TITLE_LINE.match(line)
        if match is not None:
            task_id = _one_line(match.group("id"))
            title = _one_line(match.group("title"))
            if task_id and title:
                titles.setdefault(task_id, title)
    return titles


def _bullet(entry: dict[str, Any], legacy_titles: dict[str, str]) -> str:
    """Render one task as one human-facing line, never an empty bullet (D-119)."""
    raw_task_id = _one_line(entry.get("task_id"))
    task_id = raw_task_id or "未知任务"
    title = _one_line(entry.get("title")) or legacy_titles.get(raw_task_id, "")
    if not title:
        paths = [
            path
            for item in entry.get("files_modified", [])
            if (path := _one_line(item.get("path")))
        ]
        title = task_id if raw_task_id else (paths[0] if paths else "未知任务")
    short_commit = _one_line(entry.get("commit"))[:8] or "未知提交"
    return f"- {title}（{task_id} · {short_commit}）"


def _parse_line(line: str) -> dict[str, Any] | None:
    """Return one changelog entry, or ``None`` when the line is unusable (D-068).

    A line must be a JSON object whose ``files_modified`` (when present) is a
    list of objects. Syntactically valid but differently shaped JSON — ``null``,
    ``[]``, a bare string, ``files_modified: null`` — is as bad as a JSON syntax
    error and is skipped instead of aborting the whole write.
    """
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(entry, dict):
        return None
    files = entry.get("files_modified", [])
    if not isinstance(files, list) or any(not isinstance(item, dict) for item in files):
        return None
    return entry


def _atomic_write(path: Path, text: str) -> None:
    """Temp + flush + fsync + rename, retrying Windows ``PermissionError``."""
    for attempt in range(6):
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            os.unlink(temp_name)
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)
        except BaseException:
            os.unlink(temp_name)
            raise


class ChangelogWriter:
    """Generate the changelog pair (D-068) from ``changelog.ndjson``."""

    def __init__(self, run_dir: str | Path) -> None:
        self._run_dir = Path(run_dir)
        #: Number of unparseable ndjson lines skipped by the most recent ``write``.
        self.skipped_lines = 0

    def write(self, run_id: str) -> Path:
        artifacts = self._run_dir / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        ndjson = artifacts / "changelog.ndjson"
        ndjson.touch(exist_ok=True)
        # D-068: one malformed line must not invalidate the rest of the source.
        self.skipped_lines = 0
        entries: list[dict[str, Any]] = []
        # Decode per line: one invalid UTF-8 byte must skip only its own line,
        # not abort the whole file (D-068).
        for raw in ndjson.read_bytes().splitlines():
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError:
                self.skipped_lines += 1
                continue
            if not line.strip():
                continue
            entry = _parse_line(line)
            if entry is None:
                self.skipped_lines += 1
                continue
            entries.append(entry)
        groups: dict[str, list[str]] = {name: [] for name in _SECTION_ORDER}
        legacy_titles = (
            {}
            if all(_one_line(entry.get("title")) for entry in entries)
            else _legacy_titles(artifacts)
        )
        for entry in entries:
            groups[_section(entry)].append(_bullet(entry, legacy_titles))
        lines: list[str] = ["# Changelog", "", f"## [{run_id}]", ""]
        for name, items in groups.items():
            lines += [f"### {name}", ""] + (items or ["- （无）"]) + [""]
        target = artifacts / "CHANGELOG.md"
        _atomic_write(target, "\n".join(lines).rstrip() + "\n")
        return target


__all__ = ["ChangelogWriter"]
