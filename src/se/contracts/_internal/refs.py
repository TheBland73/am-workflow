"""``check-refs`` artifact reference checks (spec-doc-contracts §7)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import common as c
from .changelog_refs import check_changelog_refs

_OPEN_FIELDS = ("question", "positions", "default_choice", "recheck_trigger", "rechecker")
_OPEN_FIELD = re.compile(
    r"^(?:[-*+]\s+)?(?:\*\*)?"
    r"(question|positions|default_choice|recheck_trigger|rechecker)"
    r"(?:\*\*)?\s*[:：]\s*(.*)$"
)
_DESIGN_HEADING = re.compile(r"^##\s+([0-9]+(?:\.[0-9]+)*)\.?\s+\S")
_TC_HEADING = re.compile(r"^###\s+(TC-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\s*$")


def _add(result: list[dict[str, Any]], rel: str, path: str, message: str, rule: str = "W4") -> None:
    result.append(c.issue(rel, rule, path, message))


def _read(path: Path, rel: str, result: list[dict[str, Any]]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _add(result, rel, "file", f"cannot read: {exc}")
        return None


def _split_list(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip() and part.strip() != "-"]


def _parse_tasks(text: str, rel: str, result: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if not re.match(r"^\s*-\s*\[[ xX]\]", line):
            continue
        match = c.TASK_LINE_RE.match(line)
        if match is None:
            _add(result, rel, f"line{line_no}", "malformed task line")
            continue
        line_id, raw = match.group(2), match.group(3)
        metadata: dict[str, str] = {}
        for chunk in raw.split(";"):
            if ":" not in chunk:
                continue
            key, value = (part.strip() for part in chunk.split(":", 1))
            metadata[key] = value
        task_id = metadata.get("id") or line_id
        tasks.append({"id": task_id, "line": line_no, "meta": metadata})
    return tasks


def _check_deps_versions_and_cycles(artifacts: Path, result: list[dict[str, Any]]) -> None:
    docs: list[tuple[str, Path, dict[str, str]]] = []
    paths = sorted(
        [p for p in artifacts.glob("*.md") if p.name != "CHANGELOG.md"],
        key=lambda p: p.name,
    )
    review_dir = artifacts / "review"
    if review_dir.is_dir():
        paths += sorted(review_dir.glob("*.md"), key=lambda p: p.name)
    for path in paths:
        rel = path.relative_to(artifacts.parent).as_posix()
        text = _read(path, rel, result)
        if text is None:
            continue
        lines, _ = c.split_frontmatter(text)
        if lines is None:
            _add(result, rel, "frontmatter", "malformed or missing frontmatter")
            continue
        fields, _ = c.parse_header(lines)
        docs.append((path.relative_to(artifacts).with_suffix("").as_posix(), path, fields))
    versions = {stem: fields.get("version") for stem, _path, fields in docs}
    edges: dict[str, set[str]] = {}
    for stem, _path, fields in docs:
        rel = f"artifacts/{Path(stem).as_posix()}.md"
        name = Path(stem).name
        edges.setdefault(name, set())
        raw = fields.get("depends_on")
        if raw is None:
            continue
        refs, errors = c.parse_depends(raw)
        for error in errors:
            _add(result, rel, "frontmatter.depends_on", error)
        for target, version in refs:
            if target not in versions:
                _add(result, rel, f"depends_on.{target}", f"missing dependency: {target}")
                continue
            if versions[target] != version:
                _add(
                    result,
                    rel,
                    f"depends_on.{target}",
                    f"version mismatch for {target}: {version} != {versions[target]}",
                )
            edges[name].add(target)
    for source in sorted(edges):
        seen: set[str] = set()
        stack = list(edges[source])
        cycle = False
        while stack:
            node = stack.pop()
            if node == source:
                cycle = True
                break
            if node in seen:
                continue
            seen.add(node)
            stack.extend(edges.get(node, ()))
        if cycle:
            rel = f"artifacts/{source}.md"
            _add(result, rel, "depends_on", f"dependency cycle (环): {source}")


def _touch_artifacts(
    artifacts: Path, result: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, str], set[str], Path]:
    task_path = artifacts / "task.md"
    task_text = _read(task_path, "artifacts/task.md", result) if task_path.is_file() else ""
    tasks = _parse_tasks(task_text or "", "artifacts/task.md", result)
    design_map: dict[str, str] = {}
    test_path = artifacts / "test.md"
    test_text: str | None = None
    if test_path.is_file():
        test_text = _read(test_path, "artifacts/test.md", result)
    else:
        _add(result, "artifacts/test.md", "path", "missing test.md")
    tc_ids: set[str] = set()
    if test_text is not None:
        for line in test_text.splitlines():
            match = _TC_HEADING.match(line.strip())
            if match is not None:
                tc_ids.add(match.group(1))
    design_path = artifacts / "design.md"
    if design_path.is_file():
        text = _read(design_path, "artifacts/design.md", result)
        if text is not None:
            numbers: dict[str, int] = {}
            for line in text.splitlines():
                match = _DESIGN_HEADING.match(line.strip())
                if match is not None:
                    numbers[match.group(1)] = numbers.get(match.group(1), 0) + 1
            for number, count in numbers.items():
                if count > 1:
                    _add(
                        result,
                        "artifacts/design.md",
                        f"design-section.{number}",
                        "ambiguous section",
                    )
                design_map[number] = str(count)
    return tasks, design_map, tc_ids, artifacts


def _check_task_refs(
    tasks: list[dict[str, Any]],
    design_map: dict[str, str],
    tc_ids: set[str],
    result: list[dict[str, Any]],
) -> set[str]:
    task_ids = {task["id"] for task in tasks}
    referenced: set[str] = set()
    for task in tasks:
        task_id, meta = task["id"], task["meta"]
        base = f"task.{task_id}"
        rel = "artifacts/task.md"
        raw_cases = meta.get("test-cases")
        if raw_cases is None or not _split_list(raw_cases):
            _add(result, rel, f"{base}.test-cases", "test-cases missing or empty")
        else:
            for tc_id in _split_list(raw_cases):
                referenced.add(tc_id)
                if tc_id not in tc_ids:
                    _add(result, rel, f"{base}.test-cases.{tc_id}", f"unknown test case: {tc_id}")
        if not _split_list(meta.get("allowed-files", "")):
            _add(result, rel, f"{base}.allowed-files", "allowed-files empty")
        kind = meta.get("kind")
        if kind is not None and kind not in c.TASK_KINDS:
            _add(result, rel, f"{base}.kind", f"invalid task kind: {kind!r}")
        raw_deps = meta.get("deps", "")
        deps = _split_list(raw_deps)
        for dep in deps:
            if dep not in task_ids:
                _add(result, rel, f"{base}.deps.{dep}", f"unknown task dependency: {dep}")
        section = meta.get("design-section")
        if section is None or not section.strip():
            _add(result, rel, f"{base}.design-section", "design-section missing")
        elif design_map.get(section.strip()) != "1":
            state = "missing" if section.strip() not in design_map else "ambiguous"
            _add(result, rel, f"{base}.design-section", f"design-section {state}: {section}")
    for tc_id in sorted(tc_ids - referenced):
        _add(result, "artifacts/test.md", f"tc.{tc_id}", f"unreferenced test case: {tc_id}")
    return task_ids


def _check_reviews(artifacts: Path, task_ids: set[str], result: list[dict[str, Any]]) -> None:
    review_dir = artifacts / "review"
    by_task: dict[str, list[str]] = {}
    if review_dir.is_dir():
        for path in sorted(review_dir.glob("*.md"), key=lambda p: p.name):
            rel = f"artifacts/review/{path.name}"
            text = _read(path, rel, result)
            if text is None:
                continue
            lines, _ = c.split_frontmatter(text)
            if lines is None:
                _add(result, rel, "frontmatter", "malformed review frontmatter")
                continue
            fields, _ = c.parse_header(lines)
            task_id = fields.get("task_id")
            if not task_id:
                _add(result, rel, "frontmatter.task_id", "missing task_id")
                continue
            if task_id not in task_ids:
                _add(result, rel, "frontmatter.task_id", f"orphan review task: {task_id}")
            if path.stem != task_id:
                _add(result, rel, "filename", f"filename stem {path.stem!r} != task_id {task_id!r}")
            by_task.setdefault(task_id, []).append(rel)
    for task_id in sorted(task_ids):
        files = by_task.get(task_id, [])
        if not files:
            _add(
                result,
                "artifacts/task.md",
                f"review.{task_id}",
                f"missing review for task: {task_id}",
            )
        for duplicate in files[1:]:
            _add(result, duplicate, "task_id", f"duplicate review for task: {task_id}")


def _check_open_questions(text: str, result: list[dict[str, Any]]) -> None:
    rel = "artifacts/discussion.md"
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    headings = [(i, line.strip()) for i, line in enumerate(lines) if line.strip().startswith("## ")]
    opens = [i for i, heading in headings if heading == "## open_questions"]
    if len(opens) != 1:
        _add(result, rel, "open_questions", "discussion.md must have one ## open_questions")
        return
    pos = opens[0]
    if headings[-1][0] != pos:
        _add(result, rel, "open_questions", "## open_questions must be the last section")
    content = "\n".join(lines[pos + 1 :]).strip()
    if not content or content == "无":
        return
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in content.splitlines():
        match = _OPEN_FIELD.match(raw.strip())
        if match is None:
            continue
        key, value = match.group(1), match.group(2).strip()
        if key == "question" or current is None:
            current = {}
            entries.append(current)
        current[key] = value
    if not entries:
        _add(result, rel, "open_questions", "open_questions has no valid entries")
        return
    for index, entry in enumerate(entries):
        for field in _OPEN_FIELDS:
            if not entry.get(field):
                _add(
                    result,
                    rel,
                    f"open_questions[{index}].{field}",
                    f"missing open_question {field}",
                )


def check_refs(run_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(run_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"run directory does not exist: {root}")
    artifacts = root / "artifacts"
    if not artifacts.is_dir():
        raise NotADirectoryError(f"artifacts directory does not exist: {artifacts}")
    result: list[dict[str, Any]] = []
    _check_deps_versions_and_cycles(artifacts, result)
    tasks, design_map, tc_ids, _ = _touch_artifacts(artifacts, result)
    task_ids = _check_task_refs(tasks, design_map, tc_ids, result)
    _check_reviews(artifacts, task_ids, result)
    discussion = artifacts / "discussion.md"
    if discussion.is_file():
        text = _read(discussion, "artifacts/discussion.md", result)
        if text is not None:
            _check_open_questions(text, result)
    check_changelog_refs(root, result)
    result.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    return result
