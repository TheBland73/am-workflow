"""Unit tests for ``se.contracts.check_schema`` (spec-doc-contracts §7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from se.contracts import check_schema

pytestmark = pytest.mark.unit


def _doc(
    *,
    doc_id: str,
    doc_type: str,
    author_role: str,
    body: str,
    depends: str = "[]",
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: 12345678\ndepends_on: {depends}\nauthor_role: {author_role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def _write_run(root: Path) -> Path:
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "proposal.md").write_text(
        _doc(
            doc_id="proposal",
            doc_type="proposal",
            author_role="pm",
            depends="[discussion@12345678]",
            body="## Context\nx\n## Proposed Solution\nx\n## ROI\nx\n## 决策依据\nx\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "discussion.md").write_text(
        _doc(
            doc_id="discussion",
            doc_type="discussion",
            author_role="orchestrator",
            body=(
                "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: x\n  quote: q\n"
                "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n"
            ),
        ),
        encoding="utf-8",
    )
    (artifacts / "test.md").write_text(
        _doc(
            doc_id="test",
            doc_type="test",
            author_role="tester",
            depends="[spec@12345678]",
            body=(
                "### TC-01\n\nrequirement: REQ-01\npreconditions: p\ninput: i\n"
                "expected: e\ndeploy_cmd: python -c 'pass'\nprobe_cmd: python -c 'pass'\n"
            ),
        ),
        encoding="utf-8",
    )
    (artifacts / "task.md").write_text(
        _doc(
            doc_id="task",
            doc_type="task",
            author_role="planner",
            depends="[design@12345678, test@12345678]",
            body=(
                "## Phase 1\n\n- [ ] t1-1 x <!-- id: t1-1; kind: coding; deps: ; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n"
            ),
        ),
        encoding="utf-8",
    )
    review = artifacts / "review" / "T1.1.md"
    review.parent.mkdir()
    review.write_text(
        _doc(
            doc_id="review-t1-1",
            doc_type="review",
            author_role="reviewer",
            depends="[task@12345678, test@12345678]",
            extra="task_id: T1.1\nattempt: 1\n",
            body="## 结论\n\nPASSED\n\n## Rubric\n\n- ok: PASSED — x\n\n## 修复建议\n\n无\n",
        ),
        encoding="utf-8",
    )
    entry = {
        "seq": 1,
        "ts": "2026-12-20T00:00:00Z",
        "task_id": "T1.1",
        "ticket_id": "T1.1-a1-N_code",
        "attempt": 1,
        "agent_role": "coder",
        "status": "HUMAN_ACCEPT",
        "human_accept": True,
        "files_modified": [{"path": "src/app.py", "change": "created"}],
        "reason": "design §1; TC-01",
        "commit": "abc123",
        "source": "code",
    }
    (artifacts / "changelog.ndjson").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return root


def test_valid_fixture_accepts_uppercase_task_id_empty_deps_and_human_accept(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert check_schema(root) == []
    after = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_review_uppercase_task_id_is_still_validated(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    path = root / "artifacts" / "review" / "T1.1.md"
    path.write_text(path.read_text(encoding="utf-8").replace("PASSED", "MAYBE"), encoding="utf-8")
    findings = check_schema(root)
    assert any(f["file"] == "artifacts/review/T1.1.md" and f["rule"] == "W2" for f in findings)


def test_missing_deps_metadata_is_still_reported(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    task = root / "artifacts" / "task.md"
    task.write_text(task.read_text(encoding="utf-8").replace("deps: ; ", ""), encoding="utf-8")
    findings = check_schema(root)
    assert any(f["file"] == "artifacts/task.md" and f["rule"] == "W1" for f in findings)


def test_changelog_malformed_numbers_and_unhashable_enums_do_not_crash(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    path = root / "artifacts" / "changelog.ndjson"
    huge = "9" * 5000
    path.write_text(f'{{"seq": {huge}}}\n', encoding="utf-8")
    first = check_schema(root)
    assert any(f["file"] == "artifacts/changelog.ndjson" for f in first)
    entry = {
        "seq": 1,
        "ts": "x",
        "task_id": "t",
        "ticket_id": "k",
        "attempt": 1,
        "agent_role": ["coder"],
        "status": {"x": 1},
        "files_modified": [],
        "reason": "r",
        "commit": "c",
        "source": ["code"],
    }
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    second = check_schema(root)
    assert len([f for f in second if f["rule"] == "W2"]) == 3


def test_single_character_evidence_ref_is_valid(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    discussion = root / "artifacts" / "discussion.md"
    discussion.write_text(
        discussion.read_text(encoding="utf-8").replace("- ref: x\n", "- ref: y\n"),
        encoding="utf-8",
    )
    assert check_schema(root) == []


def test_missing_run_directory_raises_clean_error(tmp_path: Path):
    with pytest.raises((FileNotFoundError, NotADirectoryError)):
        check_schema(tmp_path / "missing")


def test_multiline_deploy_and_probe_code_is_not_an_unknown_tc_field(tmp_path: Path) -> None:
    root = _write_run(tmp_path / "run")
    path = root / "artifacts" / "test.md"
    text = path.read_text(encoding="utf-8")
    multiline_deploy = (
        'deploy_cmd: python -c "\ntry:\n    value = 1\nexcept Exception:\n    value = 0\n"\n'
    )
    multiline_probe = (
        'probe_cmd: python -c "\ntry:\n    value = 1\nexcept Exception:\n    value = 0\n"\n'
    )
    updated = text.replace("deploy_cmd: python -c 'pass'\n", multiline_deploy).replace(
        "probe_cmd: python -c 'pass'\n", multiline_probe
    )
    assert multiline_deploy in updated and multiline_probe in updated
    path.write_text(updated, encoding="utf-8")

    findings = check_schema(root)

    assert [finding for finding in findings if finding["path"].endswith(".try")] == []
    assert findings == []
