"""Document-contract helpers for the minimal run (G-61, D-043 / D-061 / D-069).

Internal only. Two responsibilities required before the task area is sealed:

* parse ``task.md`` into frozen graph tasks, enforcing the §3.5 shape and the
  W1–W4 write checks (``spec-doc-contracts.md`` §6);
* promote artifacts ``draft -> approved -> frozen`` while rewriting every
  ``depends_on`` to the upstream's current content-hash version (§4 / §8).
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ...contracts._internal import common as c

_TASK_KEYS = frozenset(
    {
        "id",
        "kind",
        "deps",
        "design-section",
        "test-cases",
        "allowed-files",
        "retry-limit",
        "scope",
        "playbook",
        "change-type",
    }
)
_REQUIRED = ("id", "kind", "deps", "design-section", "test-cases", "allowed-files")
_DEFAULT_PLAYBOOK = {"coding": "coding.v1", "test-code": "test-code.v1"}
#: Closed dependency order (spec-doc-contracts §8), so upstream versions exist first.
_DOC_ORDER = ("discussion", "proposal", "requirement", "spec", "design", "test", "task")
_TASK_LINE = c.TASK_ITEM_RE


def _atomic_write(path: Path, text: str) -> None:
    """Temp + flush + fsync + rename (D-015); retry Windows ``PermissionError``."""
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
            Path(temp_name).unlink(missing_ok=True)
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise


def _split_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_metadata(raw: str) -> dict[str, str]:
    """Parse the ``<!-- key: value; ... -->`` payload; reject unknown keys (W3)."""
    metadata: dict[str, str] = {}
    for chunk in raw.split(";"):
        if not chunk.strip():
            continue
        key, separator, value = chunk.partition(":")
        key = key.strip()
        if not separator:
            raise ValueError(f"task.md metadata is not key:value: {chunk!r}")
        if key not in _TASK_KEYS:
            raise ValueError(f"task.md has an unknown metadata key: {key!r}")
        metadata[key] = value.strip()
    return metadata


def _build_task(
    metadata: Mapping[str, str], phase: str, line_id: str, title: str
) -> dict[str, Any]:
    """Build the graph-task shape from one parsed line (W1 / W2)."""
    missing = [key for key in _REQUIRED if key not in metadata]
    if missing:
        raise ValueError(f"task.md line is missing required metadata: {missing!r}")
    title = title.strip()
    if not title:
        raise ValueError("task.md task title must not be empty")
    change_type = metadata.get("change-type")
    if change_type is not None and change_type not in c.CHANGE_TYPES:
        raise ValueError(f"task.md has an unknown change-type: {change_type!r}")
    kind = metadata["kind"]
    if kind not in _DEFAULT_PLAYBOOK:
        raise ValueError(f"task.md has an unknown kind: {kind!r}")
    playbook = metadata.get("playbook") or _DEFAULT_PLAYBOOK[kind]
    if playbook not in _DEFAULT_PLAYBOOK.values():
        raise ValueError(f"task.md has an unknown playbook: {playbook!r}")
    allowed_files = _split_list(metadata["allowed-files"])
    if not allowed_files:
        raise ValueError("task.md allowed-files must not be empty")
    retry_limit = int(metadata.get("retry-limit", "3"))
    if not 1 <= retry_limit <= 10:
        raise ValueError(f"task.md retry-limit out of range: {retry_limit}")
    deps = [] if metadata["deps"] in {"", "-"} else _split_list(metadata["deps"])
    task: dict[str, Any] = {
        "id": metadata["id"] or line_id,
        "phase": phase,
        "kind": kind,
        "playbook": playbook,
        "title": title,
        "deps": deps,
        "allowed_files": allowed_files,
        "anchors": {
            "design_section": metadata["design-section"],
            "test_cases": _split_list(metadata["test-cases"]),
        },
        "retry_limit": retry_limit,
    }
    if change_type is not None:
        task["change_type"] = change_type
    return task


def parse_task_items(text: str) -> list[dict[str, Any]]:
    """Parse ``task.md`` into task dicts; ``phase`` comes from ``## Phase <phase>``.

    W1: a line that looks like a task item (``- [ ]`` / ``- [x]`` / ``- [X]``) but
    does not exactly match a §3.5 line is rejected, never silently skipped. The
    same holds for a ``## Phase`` heading that is not exactly ``## Phase <name>``.
    """
    phase: str | None = None
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        heading = re.fullmatch(r"## Phase (\S+)\s*", line)
        if heading is not None:
            phase = heading.group(1)
            continue
        if re.match(r"^## Phase\b", line):
            raise ValueError(f"task.md has a malformed '## Phase' heading: {line!r}")
        match = _TASK_LINE.match(line)
        if match is None:
            # Checkbox-shaped lines are task items; a Markdown link item
            # (``- [label](url)``) is not. Anything else is body prose.
            checkbox = re.match(r"^\s*-\s*\[[ xX]\]", line) or re.match(
                r"^\s*-\s*\[[^\]]*\]\s*$", line
            )
            if checkbox:
                raise ValueError(f"task.md task line does not match the task-item shape: {line!r}")
            continue
        if phase is None:
            raise ValueError("task.md task line appears before any '## Phase' heading")
        items.append(
            _build_task(
                _parse_metadata(match.group("meta")),
                phase,
                match.group("id"),
                match.group("title"),
            )
        )
    if not items:
        raise ValueError("task.md contains no task items")
    identifiers = [item["id"] for item in items]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("task.md contains duplicate task ids")
    known = set(identifiers)
    for item in items:
        unknown = [dep for dep in item["deps"] if dep not in known]
        if unknown:
            raise ValueError(f"task.md deps reference unknown tasks: {unknown!r}")
    return items


def _check_anchors(items: list[dict[str, Any]], design: str, test: str) -> None:
    """W4: every ``design-section`` and ``test-cases`` anchor must resolve."""
    headings = [line.strip() for line in design.splitlines() if line.startswith("## ")]
    cases = {
        line.removeprefix("### ").strip() for line in test.splitlines() if line.startswith("### ")
    }
    for item in items:
        anchors = item["anchors"]
        section = anchors["design_section"]
        # §3.4: ``design-section: 1`` must match ``## 1. ...`` exactly once and
        # must not also match a sub-numbered ``## 1.2 ...`` heading.
        pattern = re.compile(rf"^##\s+{re.escape(section)}(?:\.(?!\d)|\s|$)")
        matches = [heading for heading in headings if pattern.match(heading)]
        if len(matches) != 1:
            raise ValueError(f"design-section {section!r} does not uniquely resolve in design.md")
        missing = [case for case in anchors["test_cases"] if case not in cases]
        if missing:
            raise ValueError(f"test-cases reference unknown TC ids: {missing!r}")


def coding_tasks_from_task_md(run_dir: Path) -> list[dict[str, Any]]:
    """Read ``task.md`` and validate its anchors against ``design.md`` / ``test.md``."""
    artifacts = Path(run_dir) / "artifacts"
    items = parse_task_items((artifacts / "task.md").read_text(encoding="utf-8"))
    _check_anchors(
        items,
        (artifacts / "design.md").read_text(encoding="utf-8"),
        (artifacts / "test.md").read_text(encoding="utf-8"),
    )
    return items


def _dependency_refs(line: str) -> list[str]:
    raw = line.removeprefix("depends_on:").strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        raise ValueError(f"invalid depends_on line: {line!r}")
    return [ref.strip() for ref in raw[1:-1].split(",") if ref.strip()]


def _doc_id(lines: list[str], fallback: str) -> str:
    for line in lines:
        if line.startswith("doc_id:"):
            return line.partition(":")[2].strip()
    return fallback


def freeze_documents(
    run_dir: Path, target: str = "frozen"
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Promote every artifact to ``target`` and rewrite ``depends_on`` (D-061 / D-069).

    D-061 splits the promotion in two steps: ``target="approved"`` once every
    planning task has ``PASS``ed, and ``target="frozen"`` as part of the seal
    action after the run entered ``completed`` / ``failed``. Each pass recomputes
    its own versions because the ``doc_status`` line participates in the content
    hash (D-069). All documents are validated in memory before anything is
    written, so a bad artifact never leaves the set half-promoted.
    """
    if target not in {"approved", "frozen"}:
        raise ValueError(f"unknown document status target: {target!r}")
    source = "draft" if target == "approved" else "approved"
    artifacts = Path(run_dir) / "artifacts"
    versions: dict[str, str] = {}
    events: list[dict[str, Any]] = []
    pending: list[tuple[Path, str]] = []
    for stem in _DOC_ORDER:
        path = artifacts / f"{stem}.md"
        lines = path.read_text(encoding="utf-8").splitlines()
        version_at = next((i for i, line in enumerate(lines) if line.startswith("version:")), None)
        if version_at is None:
            raise ValueError(f"{path.name} has no version line")
        content: list[str] = []
        for index, line in enumerate(lines):
            if index == version_at:
                continue
            if line.startswith("depends_on:"):
                updated: list[str] = []
                for ref in _dependency_refs(line):
                    name, _, _ = ref.partition("@")
                    if name not in versions:
                        raise ValueError(f"{path.name} depends on unprocessed artifact {name!r}")
                    updated.append(f"{name}@{versions[name]}")
                line = f"depends_on: [{', '.join(updated)}]"
            elif line.startswith("doc_status:"):
                line = f"doc_status: {target}"
            content.append(line)
        # D-069: hash the normalized text without the version line.
        digest = hashlib.sha256(
            "\n".join(line.rstrip() for line in content).encode("utf-8")
        ).hexdigest()[:8]
        content.insert(version_at, f"version: {digest}")
        pending.append((path, "\n".join(content)))
        versions[stem] = digest
        doc_id = _doc_id(content, stem)
        events.append(
            {
                "event": "doc_status_changed",
                # G-78 / D-093: the artifact path is mandatory so UI can attribute
                # the transition to a concrete document.
                "artifact": path.relative_to(run_dir).as_posix(),
                "doc_id": doc_id,
                "from": source,
                "to": target,
            }
        )
    review_dir = artifacts / "review"
    if target == "frozen" and review_dir.is_dir():
        for path in sorted(review_dir.glob("*.md")):
            lines = path.read_text(encoding="utf-8").splitlines()
            if not any(line.startswith("doc_status: approved") for line in lines):
                continue
            version_at = next(
                (i for i, line in enumerate(lines) if line.startswith("version:")), None
            )
            if version_at is None:
                raise ValueError(f"{path.name} has no version line")
            content = []
            for index, line in enumerate(lines):
                if index == version_at:
                    continue
                if line.startswith("depends_on:"):
                    updated = []
                    for ref in _dependency_refs(line):
                        name, _, _ = ref.partition("@")
                        if name not in versions:
                            raise ValueError(
                                f"{path.name} depends on unprocessed artifact {name!r}"
                            )
                        updated.append(f"{name}@{versions[name]}")
                    line = f"depends_on: [{', '.join(updated)}]"
                content.append(line)
            digest = hashlib.sha256(
                "\n".join(line.rstrip() for line in content).encode("utf-8")
            ).hexdigest()[:8]
            content.insert(version_at, f"version: {digest}")
            pending.append((path, "\n".join(content)))
    for path, text in pending:
        _atomic_write(path, text)
    return versions, events
