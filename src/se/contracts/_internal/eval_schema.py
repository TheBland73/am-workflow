"""Evaluation directory and template checks for ``check_schema`` (§11)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ...evaluation import validate_record
from . import common as c

_EVAL_ID_RE = re.compile(r"^eval-\d{4}$")
_PROPOSAL_RE = re.compile(r"^proposal-\d{4}-r[1-9]\d*\.md$")
_HD_RE = re.compile(r"^hd-\d{4}\.(json|md)$")
_ACC_RE = re.compile(r"^acceptance-\d{4}\.json$")
_REVISION_ID_RE = re.compile(r"^proposal-(\d{4})-r([1-9]\d*)$")
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_PART_HEADINGS = frozenset(("## Context", "## Proposed Solution", "## ROI", "## 决策依据"))
_DRAFT_KEYS = frozenset(
    (
        "schema_version",
        "evaluation_id",
        "cycle_id",
        "round_no",
        "new_revision_id",
        "parent_revision_id",
        "parent_content_hash",
        "human_decision_id",
        "author_revision_chunk_chars",
        "parts",
    )
)
_DRAFT_PART_KEYS = frozenset(("part_no", "part_total", "heading", "original_hash", "content"))
_SEATS = frozenset(("requirement", "feasibility", "delivery"))
_EVAL_FILES = frozenset(
    (
        "plan.json",
        "request.json",
        "input-snapshot.json",
        "decision.json",
        "evaluation.md",
        "revision-request.json",
        "author-response.json",
    )
)
_RECORD_KINDS = {
    "plan.json": "evaluation_plan",
    "request.json": "evaluation_request",
    "input-snapshot.json": "input_snapshot",
    "decision.json": "decision",
    "revision-request.json": "revision_request",
    "author-response.json": "author_response",
}
_REPORT_HEADINGS = (
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
)
_HD_HEADINGS = (
    "## 决定",
    "## 理由",
    "## 豁免的问题与接受的风险",
    "## 下游约束",
    "## 对应自动评价",
)


def _read_text(path: Path, rel: str, result: list[dict[str, Any]]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        result.append(c.issue(rel, "EVAL", "file", f"cannot read: {exc}"))
        return None


def _load_and_validate(path: Path, rel: str, kind: str, result: list[dict[str, Any]]) -> None:
    text = _read_text(path, rel, result)
    if text is None:
        return
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        result.append(c.issue(rel, "W1", "record", f"invalid JSON: {exc}"))
        return
    if not isinstance(value, dict):
        result.append(c.issue(rel, "W1", "record", "record must be a JSON object"))
        return
    try:
        validate_record(kind, value)
    except Exception as exc:  # noqa: BLE001 - every validator failure is a finding
        result.append(c.issue(rel, "EVAL", "record", f"{kind}: {exc}"))


def _draft_problem(value: Any, eid: str) -> str | None:
    if not isinstance(value, dict) or set(value) != _DRAFT_KEYS:
        return "author draft fields invalid"
    if value["schema_version"] != "se.evaluation.author-draft.v1":
        return "author draft schema_version invalid"
    round_no = value["round_no"]
    if type(round_no) is not int or round_no < 1 or eid != f"eval-{round_no:04d}":
        return "author draft evaluation/round invalid"
    if value["evaluation_id"] != eid or value["cycle_id"] != "ecycle-0001":
        return "author draft identity invalid"
    new_id, old_id = value["new_revision_id"], value["parent_revision_id"]
    if not (isinstance(new_id, str) and isinstance(old_id, str)):
        return "author draft revision id invalid"
    new_match = _REVISION_ID_RE.fullmatch(new_id)
    old_match = _REVISION_ID_RE.fullmatch(old_id)
    if new_match is None or old_match is None:
        return "author draft revision id invalid"
    if (
        new_match.group(1) != old_match.group(1)
        or int(new_match.group(2)) != int(old_match.group(2)) + 1
    ):
        return "author draft revision binding invalid"
    if (
        not isinstance(value["parent_content_hash"], str)
        or _HASH_RE.fullmatch(value["parent_content_hash"]) is None
    ):
        return "author draft parent hash invalid"
    hd = value["human_decision_id"]
    if hd is not None and not (isinstance(hd, str) and re.fullmatch(r"hd-\d{4}", hd)):
        return "author draft human decision invalid"
    chunk = value["author_revision_chunk_chars"]
    if type(chunk) is not int or chunk < 1:
        return "author draft chunk budget invalid"
    parts = value["parts"]
    if not isinstance(parts, list) or not 1 <= len(parts) <= 10_000:
        return "author draft parts invalid"
    total = parts[0].get("part_total") if isinstance(parts[0], dict) else None
    if type(total) is not int or total < 2:
        return "author draft part total invalid"
    if len(parts) > total:
        return "author draft part position invalid"
    for index, part in enumerate(parts, 1):
        if not isinstance(part, dict) or set(part) != _DRAFT_PART_KEYS:
            return "author draft part fields invalid"
        if type(part["part_no"]) is not int or part["part_no"] != index:
            return "author draft part position invalid"
        if type(part["part_total"]) is not int or part["part_total"] != total:
            return "author draft part position invalid"
        if not isinstance(part["heading"], str) or part["heading"] not in _PART_HEADINGS:
            return "author draft heading invalid"
        if (
            not isinstance(part["original_hash"], str)
            or _HASH_RE.fullmatch(part["original_hash"]) is None
        ):
            return "author draft original hash invalid"
        content = part["content"]
        if not isinstance(content, str) or not content.strip() or len(content) > chunk:
            return "author draft content invalid"
    return None


def _check_author_draft(path: Path, rel: str, eid: str, result: list[dict[str, Any]]) -> None:
    text = _read_text(path, rel, result)
    if text is None:
        return
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        result.append(c.issue(rel, "W1", "record", f"author draft invalid JSON: {exc}"))
        return
    if (problem := _draft_problem(value, eid)) is not None:
        result.append(c.issue(rel, "EVAL", "record", problem))


def _check_report_md(rel: str, eval_id: str, text: str, result: list[dict[str, Any]]) -> None:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    expected = (
        "report_type: evaluation",
        f"report_version: {c.REPORT_VERSION}",
        f"evaluation_id: {eval_id}",
    )
    if tuple(line.strip() for line in lines[:3]) != expected:
        result.append(c.issue(rel, "EVAL", "header", "invalid report YAML header"))
    if len(lines) < 4 or lines[3].strip() != "":
        result.append(c.issue(rel, "EVAL", "header", "header must end with blank line"))
    if not any(line.strip() == "# 多智能体评价报告" for line in lines):
        result.append(c.issue(rel, "EVAL", "title", "missing report title"))
    positions = []
    for heading in _REPORT_HEADINGS:
        hits = [i for i, line in enumerate(lines) if line.strip() == heading]
        if not hits:
            result.append(c.issue(rel, "EVAL", "sections", f"missing section: {heading}"))
        else:
            positions.append(hits[0])
    if len(positions) == len(_REPORT_HEADINGS) and positions != sorted(positions):
        result.append(c.issue(rel, "EVAL", "sections", "report sections out of order"))


def _check_hd_md(rel: str, text: str, result: list[dict[str, Any]]) -> None:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not any(line.strip() == "# 人工决定报告" for line in lines):
        result.append(c.issue(rel, "EVAL", "title", "missing human decision title"))
    positions = []
    for heading in _HD_HEADINGS:
        hits = [i for i, line in enumerate(lines) if line.strip() == heading]
        if not hits:
            result.append(c.issue(rel, "EVAL", "sections", f"missing section: {heading}"))
        else:
            positions.append(hits[0])
    if len(positions) == len(_HD_HEADINGS) and positions != sorted(positions):
        result.append(c.issue(rel, "EVAL", "sections", "human decision sections out of order"))


def _check_targets(root: Path, result: list[dict[str, Any]]) -> None:
    targets = root / "targets"
    if not targets.exists():
        return
    if not targets.is_dir():
        result.append(c.issue("targets", "W4", "path", "targets must be a directory"))
        return
    for entry in sorted(targets.iterdir(), key=lambda p: p.name):
        rel = f"targets/{entry.name}"
        if entry.is_dir():
            result.append(c.issue(rel, "W4", "path", f"unknown targets directory: {entry.name}"))
        elif entry.name == "goal.json":
            _load_and_validate(entry, rel, "goal_snapshot", result)
        elif not _PROPOSAL_RE.fullmatch(entry.name):
            result.append(c.issue(rel, "W4", "path", f"invalid target file: {entry.name}"))


def _check_eval_dir(entry_dir: Path, rel: str, result: list[dict[str, Any]]) -> None:
    for entry in sorted(entry_dir.iterdir(), key=lambda p: p.name):
        child = f"{rel}/{entry.name}"
        if entry.is_dir():
            if entry.name == "reviews":
                _check_reviews(entry, child, result)
            elif entry.name == "human-decisions":
                _check_human_decisions(entry, child, result)
            else:
                result.append(c.issue(child, "W4", "path", f"unknown eval subdir: {entry.name}"))
        elif entry.name == "evaluation.md":
            text = _read_text(entry, child, result)
            if text is not None:
                _check_report_md(child, entry_dir.name, text, result)
        elif entry.name in _RECORD_KINDS:
            _load_and_validate(entry, child, _RECORD_KINDS[entry.name], result)
        elif entry.name == "author-draft.json":
            _check_author_draft(entry, child, entry_dir.name, result)
        else:
            result.append(c.issue(child, "W4", "path", f"unknown eval file: {entry.name}"))


def _check_reviews(reviews: Path, rel: str, result: list[dict[str, Any]]) -> None:
    if not reviews.is_dir():
        result.append(c.issue(rel, "W4", "path", "reviews must be a directory"))
        return
    for entry in sorted(reviews.iterdir(), key=lambda p: p.name):
        child = f"{rel}/{entry.name}"
        if entry.is_dir():
            result.append(c.issue(child, "W4", "path", "reviews cannot contain subdirectories"))
        elif entry.suffix == ".json" and entry.stem in _SEATS and entry.name == entry.name.lower():
            _load_and_validate(entry, child, "review", result)
        else:
            result.append(c.issue(child, "W4", "path", f"invalid review file: {entry.name}"))


def _check_human_decisions(directory: Path, rel: str, result: list[dict[str, Any]]) -> None:
    if not directory.is_dir():
        result.append(c.issue(rel, "W4", "path", "human-decisions must be a directory"))
        return
    for entry in sorted(directory.iterdir(), key=lambda p: p.name):
        child = f"{rel}/{entry.name}"
        match = _HD_RE.fullmatch(entry.name)
        if entry.is_dir() or match is None:
            result.append(
                c.issue(child, "W4", "path", f"invalid human decision file: {entry.name}")
            )
        elif match.group(1) == "json":
            _load_and_validate(entry, child, "human_decision", result)
        else:
            text = _read_text(entry, child, result)
            if text is not None:
                _check_hd_md(child, text, result)


def _check_evaluations(root: Path, result: list[dict[str, Any]]) -> None:
    evaluations = root / "evaluations"
    if not evaluations.exists():
        return
    if not evaluations.is_dir():
        result.append(c.issue("evaluations", "W4", "path", "evaluations must be a directory"))
        return
    for entry in sorted(evaluations.iterdir(), key=lambda p: p.name):
        rel = f"evaluations/{entry.name}"
        if not entry.is_dir():
            result.append(
                c.issue(rel, "W4", "path", f"evaluations entry must be directory: {entry.name}")
            )
            continue
        if not _EVAL_ID_RE.fullmatch(entry.name):
            result.append(c.issue(rel, "W4", "path", f"invalid evaluation id: {entry.name}"))
            continue
        _check_eval_dir(entry, rel, result)


def _check_acceptances(root: Path, result: list[dict[str, Any]]) -> None:
    acceptances = root / "acceptances"
    if not acceptances.exists():
        return
    if not acceptances.is_dir():
        result.append(c.issue("acceptances", "W4", "path", "acceptances must be a directory"))
        return
    for entry in sorted(acceptances.iterdir(), key=lambda p: p.name):
        rel = f"acceptances/{entry.name}"
        if entry.is_dir():
            result.append(c.issue(rel, "W4", "path", f"unknown acceptances dir: {entry.name}"))
        elif not _ACC_RE.fullmatch(entry.name):
            result.append(c.issue(rel, "W4", "path", f"invalid acceptance file: {entry.name}"))
        else:
            _load_and_validate(entry, rel, "acceptance_record", result)


def check_evaluation(root: Path, result: list[dict[str, Any]]) -> None:
    """Validate targets/, evaluations/ and acceptances/ into ``result``."""
    _check_targets(root, result)
    _check_evaluations(root, result)
    _check_acceptances(root, result)
