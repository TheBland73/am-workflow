"""``check-vocab`` closed vocabularies and forbidden tokens (§7)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import common as c

_FORBIDDEN_WORD = re.compile(
    r"(?<![A-Za-z0-9_])(require|in_review|stale|archived)(?![A-Za-z0-9_])", re.I
)
_SCAN_DIRS = ("artifacts", "targets", "evaluations", "acceptances")


def _add(
    result: list[dict[str, Any]], rel: str, path: str, message: str, rule: str = "VOCAB"
) -> None:
    result.append(c.issue(rel, rule, path, message))


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _scan_paths(root: Path) -> Iterator[tuple[str, Path]]:
    for name in _SCAN_DIRS:
        base = root / name
        if not base.exists():
            continue
        if base.is_file():
            yield name, base
            continue
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*"), key=lambda p: p.as_posix()):
            yield path.relative_to(root).as_posix(), path
    for path in sorted(root.iterdir(), key=lambda p: p.name):
        if path.name.lower().find("outbox") >= 0:
            yield path.name, path


def _check_path_tokens(rel: str, result: list[dict[str, Any]]) -> None:
    low = rel.lower()
    if "outbox" in low:
        _add(result, rel, "path", "forbidden token outbox in path", "FORBIDDEN")
    stem = Path(rel).stem.lower()
    if stem == "require" or rel.lower().endswith("/require"):
        _add(result, rel, "path", "forbidden artifact require/require.md", "FORBIDDEN")


def _check_markdown(rel: str, text: str, result: list[dict[str, Any]]) -> None:
    lines, body = c.split_frontmatter(text)
    if lines is not None:
        fields, _ = c.parse_header(lines)
        enums = (
            ("type", c.DOC_TYPES),
            ("doc_status", c.DOC_STATUSES),
            ("author_role", c.AUTHOR_ROLES),
        )
        for key, allowed in enums:
            value = fields.get(key)
            if value is not None and value not in allowed:
                _add(result, rel, f"frontmatter.{key}", f"invalid {key}: {value!r}")
    if rel == "artifacts/task.md":
        _check_task_metadata(rel, body, result)
    section = c.section_text(body, "## 结论")
    if rel.startswith("artifacts/review/") and section is not None:
        verdict_lines = [line.strip() for line in section.splitlines() if line.strip()]
        if verdict_lines and verdict_lines[0] not in {"PASSED", "NOT_CONFIRMED"}:
            _add(result, rel, "sections.结论", f"invalid review verdict: {verdict_lines[0]!r}")


def _check_task_metadata(rel: str, body: str, result: list[dict[str, Any]]) -> None:
    for idx, line in enumerate(body.splitlines(), 1):
        if not re.match(r"^\s*-\s*\[[ xX]\]", line):
            continue
        match = c.TASK_LINE_RE.match(line)
        if match is None:
            continue
        metadata: dict[str, str] = {}
        for chunk in match.group(3).split(";"):
            if ":" not in chunk:
                continue
            key, value = (part.strip() for part in chunk.split(":", 1))
            metadata[key] = value
        kind = metadata.get("kind")
        if kind is not None and kind not in c.TASK_KINDS:
            _add(result, rel, f"line{idx}.kind", f"invalid task kind: {kind!r}")
        playbook = metadata.get("playbook")
        if playbook is not None and playbook not in c.PLAYBOOKS:
            _add(result, rel, f"line{idx}.playbook", f"invalid playbook: {playbook!r}")
        change_type = metadata.get("change-type")
        if change_type is not None and change_type not in c.CHANGE_TYPES:
            _add(result, rel, f"line{idx}.change-type", f"invalid change-type: {change_type!r}")


def _check_changelog(rel: str, text: str, result: list[dict[str, Any]]) -> None:
    expected = 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not raw.strip():
            continue
        expected += 1
        try:
            entry = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(entry, dict):
            continue
        for key, allowed in (
            ("agent_role", c.AGENT_ROLES),
            ("status", c.CHANGELOG_STATUSES),
        ):
            value = entry.get(key)
            if key in entry and (not isinstance(value, str) or value not in allowed):
                _add(result, rel, f"line{expected}.{key}", f"invalid {key}: {value!r}")
        if "source" in entry and entry["source"] != "code":
            _add(result, rel, f"line{expected}.source", "source must be code")
        if "title" in entry:
            title = entry["title"]
            if not isinstance(title, str) or not title.strip():
                _add(result, rel, f"line{expected}.title", "title must be non-empty text")
        if "change_type" in entry:
            change_type = entry["change_type"]
            if not isinstance(change_type, str) or change_type not in c.CHANGE_TYPES:
                _add(
                    result,
                    rel,
                    f"line{expected}.change_type",
                    f"invalid change_type: {change_type!r}",
                )
        files = entry.get("files_modified")
        if isinstance(files, list):
            for idx, item in enumerate(files):
                if not isinstance(item, dict):
                    continue
                change = item.get("change")
                if "change" in item and (
                    not isinstance(change, str) or change not in c.CHANGELOG_CHANGES
                ):
                    _add(
                        result,
                        rel,
                        f"line{expected}.files_modified[{idx}].change",
                        f"invalid change: {change!r}",
                    )


def _check_tokens(rel: str, text: str, result: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    for match in _FORBIDDEN_WORD.finditer(text):
        token = match.group(1).lower()
        if token in seen:
            continue
        seen.add(token)
        _add(result, rel, "token", f"forbidden token: {token}", "FORBIDDEN")


def check_vocab(run_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(run_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"run directory does not exist: {root}")
    result: list[dict[str, Any]] = []
    for rel, path in _scan_paths(root):
        _check_path_tokens(rel, result)
        if not path.is_file():
            continue
        text = _read(path)
        if text is None:
            continue
        _check_tokens(rel, text, result)
        if rel.startswith("artifacts/") and path.suffix in {".md"}:
            if rel == "artifacts/changelog.ndjson":
                continue
            _check_markdown(rel, text, result)
        if rel == "artifacts/changelog.ndjson":
            _check_changelog(rel, text, result)
    result.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    return result
