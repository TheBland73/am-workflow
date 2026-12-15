"""Changelog domain package (G-63, D-068); public API is ``ChangelogWriter``."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

_SECTIONS = {"created": "Added", "modified": "Changed", "deleted": "Removed"}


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
        groups: dict[str, list[str]] = {
            name: [] for name in ("Added", "Changed", "Fixed", "Removed")
        }
        for entry in entries:
            for item in entry.get("files_modified", []):
                change = item.get("change")
                section = _SECTIONS.get(change, "Changed") if isinstance(change, str) else "Changed"
                groups[section].append(
                    f"- {entry.get('task_id')} @ {entry.get('commit')} — {item.get('path')}"
                )
        lines: list[str] = ["# Changelog", "", f"## [{run_id}]", ""]
        for name, items in groups.items():
            lines += [f"### {name}", ""] + (items or ["- （无）"]) + [""]
        target = artifacts / "CHANGELOG.md"
        _atomic_write(target, "\n".join(lines).rstrip() + "\n")
        return target


__all__ = ["ChangelogWriter"]
