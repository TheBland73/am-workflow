"""Unit tests for ``se.contracts.check_refs`` (spec-doc-contracts §7)."""

from __future__ import annotations

from pathlib import Path

import pytest

from se.contracts import check_refs

pytestmark = pytest.mark.unit


def _doc(
    doc_id: str,
    doc_type: str,
    role: str,
    version: str,
    depends: str,
    body: str,
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: {version}\ndepends_on: [{depends}]\nauthor_role: {role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def _run(tmp_path: Path) -> Path:
    root = tmp_path / "run"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "discussion.md").write_text(
        _doc(
            "discussion",
            "discussion",
            "orchestrator",
            "11111111",
            "",
            "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: r\n  quote: q\n"
            "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "proposal.md").write_text(
        _doc("proposal", "proposal", "pm", "22222222", "discussion@11111111", "body\n"),
        encoding="utf-8",
    )
    (artifacts / "requirement.md").write_text(
        _doc(
            "requirement",
            "requirement",
            "pm",
            "33333333",
            "proposal@22222222, discussion@11111111",
            "body\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "spec.md").write_text(
        _doc("spec", "spec", "pm", "44444444", "requirement@33333333", "body\n"),
        encoding="utf-8",
    )
    (artifacts / "design.md").write_text(
        _doc(
            "design",
            "design",
            "architect",
            "55555555",
            "spec@44444444",
            "## 1. 架构总览\nx\n## 1.2 子模块\ny\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "test.md").write_text(
        _doc("test", "test", "tester", "66666666", "spec@44444444", "### TC-01\n"),
        encoding="utf-8",
    )
    (artifacts / "task.md").write_text(
        _doc(
            "task",
            "task",
            "planner",
            "77777777",
            "design@55555555, test@66666666",
            "## Phase 1\n\n- [ ] T1.1 x <!-- id: T1.1; kind: coding; deps: -; "
            "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n",
        ),
        encoding="utf-8",
    )
    review = artifacts / "review" / "T1.1.md"
    review.parent.mkdir()
    review.write_text(
        _doc(
            "review-t1-1",
            "review",
            "reviewer",
            "88888888",
            "task@77777777, test@66666666",
            "body\n",
            "task_id: T1.1\nattempt: 1\n",
        ),
        encoding="utf-8",
    )
    return root


def test_valid_fixture_returns_empty_and_read_only(tmp_path: Path):
    root = _run(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert check_refs(root) == []
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_dependency_version_mismatch_missing_and_cycle(tmp_path: Path):
    root = _run(tmp_path)
    proposal = root / "artifacts" / "proposal.md"
    proposal.write_text(
        proposal.read_text(encoding="utf-8").replace("discussion@11111111", "discussion@99999999"),
        encoding="utf-8",
    )
    findings = check_refs(root)
    assert any(f["file"] == "artifacts/proposal.md" for f in findings)
    discussion = root / "artifacts" / "discussion.md"
    discussion.write_text(
        discussion.read_text(encoding="utf-8").replace(
            "depends_on: []", "depends_on: [proposal@22222222]"
        ),
        encoding="utf-8",
    )
    findings = check_refs(root)
    assert any("cycle" in f["message"].lower() for f in findings)


def test_task_and_test_case_references(tmp_path: Path):
    root = _run(tmp_path)
    task = root / "artifacts" / "task.md"
    task.write_text(
        task.read_text(encoding="utf-8")
        .replace("test-cases: TC-01;", "test-cases: TC-99;")
        .replace("allowed-files: src/app.py;", "allowed-files: ;")
        .replace("deps: -;", "deps: T9.9;"),
        encoding="utf-8",
    )
    findings = check_refs(root)
    files = {f["file"] for f in findings}
    assert "artifacts/task.md" in files
    assert "artifacts/test.md" in files


def test_review_mapping_and_open_questions(tmp_path: Path):
    root = _run(tmp_path)
    review = root / "artifacts" / "review" / "T1.1.md"
    review.write_text(
        review.read_text(encoding="utf-8").replace("task_id: T1.1", "task_id: T9.9"),
        encoding="utf-8",
    )
    discussion = root / "artifacts" / "discussion.md"
    discussion.write_text(
        discussion.read_text(encoding="utf-8").replace(
            "## open_questions\n\n无\n",
            "## open_questions\n\n- question: q\n  positions: p\n",
        ),
        encoding="utf-8",
    )
    findings = check_refs(root)
    files = {f["file"] for f in findings}
    assert "artifacts/review/T1.1.md" in files
    assert "artifacts/discussion.md" in files
    with pytest.raises((FileNotFoundError, NotADirectoryError, OSError)):
        check_refs(tmp_path / "missing")
