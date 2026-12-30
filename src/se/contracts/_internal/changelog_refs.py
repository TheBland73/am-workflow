"""Changelog consistency checks for ``check_refs`` (spec-doc-contracts §7/§8)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from . import common as c

_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _add(result: list[dict[str, Any]], file: str, path: str, message: str) -> None:
    result.append(c.issue(file, "W4", path, message))


def _git_changes(project: Path, commit: str) -> list[tuple[str, str]] | None:
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(project),
                "-c",
                "core.quotepath=false",
                "diff",
                "--name-status",
                "--no-renames",
                f"{commit}^1",
                commit,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    changes: list[tuple[str, str]] = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        status, _, path = line.partition("\t")
        if not path:
            continue
        code = status[:1]
        change = "created" if code == "A" else "deleted" if code == "D" else "modified"
        changes.append((path, change))
    return changes


def _state_ids(root: Path, result: list[dict[str, Any]]) -> tuple[set[str], set[str], bool]:
    path = root / "state.json"
    if not path.is_file():
        _add(result, "state.json", "path", "state.json missing")
        return set(), set(), False
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _add(result, "state.json", "json", f"invalid state.json: {exc}")
        return set(), set(), False
    if not isinstance(state, dict):
        _add(result, "state.json", "record", "state.json must be an object")
        return set(), set(), False
    tasks = state.get("tasks")
    tickets = state.get("tickets")
    task_ids = (
        {item["id"] for item in tasks if isinstance(item, dict) and isinstance(item.get("id"), str)}
        if isinstance(tasks, list)
        else set()
    )
    ticket_ids = (
        {
            item["id"]
            for item in tickets
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        if isinstance(tickets, list)
        else set()
    )
    return task_ids, ticket_ids, True


def check_changelog_refs(root: Path, result: list[dict[str, Any]]) -> None:
    changelog = root / "artifacts" / "changelog.ndjson"
    if not changelog.is_file():
        return
    state_path = root / "state.json"
    project = root / "project"
    # Legacy artifacts-only fixtures have neither state nor project: keep #58 behavior.
    if not state_path.exists() and not project.exists():
        return
    rel = "artifacts/changelog.ndjson"
    try:
        text = changelog.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _add(result, rel, "file", f"cannot read changelog: {exc}")
        return
    task_ids, ticket_ids, state_ok = _state_ids(root, result)
    for line_no, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        base = f"line{line_no}"
        if state_ok:
            task_id = entry.get("task_id")
            if not isinstance(task_id, str) or task_id not in task_ids:
                _add(result, rel, f"{base}.task_id", f"unknown task_id: {task_id!r}")
            ticket_id = entry.get("ticket_id")
            if not isinstance(ticket_id, str) or ticket_id not in ticket_ids:
                _add(result, rel, f"{base}.ticket_id", f"unknown ticket_id: {ticket_id!r}")
        commit = entry.get("commit")
        if not isinstance(commit, str) or _COMMIT_RE.fullmatch(commit) is None:
            _add(result, rel, f"{base}.commit", f"invalid commit: {commit!r}")
            continue
        actual = _git_changes(project, commit)
        if actual is None:
            _add(result, rel, f"{base}.commit", f"commit not found in project: {commit}")
            continue
        files = entry.get("files_modified")
        listed: list[tuple[str, str]] = []
        if isinstance(files, list):
            for item in files:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("path"), str)
                    and isinstance(item.get("change"), str)
                ):
                    listed.append((item["path"], item["change"]))
        if sorted(listed) != sorted(actual):
            _add(result, rel, f"{base}.files_modified", "files_modified does not match commit diff")
