"""Unit tests for changelog consistency in ``se.contracts.check_refs``."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from se.contracts import check_refs

pytestmark = pytest.mark.unit


def _doc(doc_id: str, doc_type: str, role: str, version: str, depends: str, body: str) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: {version}\ndepends_on: [{depends}]\nauthor_role: {role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n---\n\n{body}"
    )


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run(tmp_path: Path) -> Path:
    root = tmp_path / "run"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    _write(
        artifacts / "discussion.md",
        _doc(
            "discussion",
            "discussion",
            "orchestrator",
            "11111111",
            "",
            "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: r\n  quote: q\n"
            "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n",
        ),
    )
    _write(
        artifacts / "proposal.md",
        _doc("proposal", "proposal", "pm", "22222222", "discussion@11111111", "x\n"),
    )
    _write(
        artifacts / "requirement.md",
        _doc(
            "requirement",
            "requirement",
            "pm",
            "33333333",
            "proposal@22222222, discussion@11111111",
            "x\n",
        ),
    )
    _write(
        artifacts / "spec.md", _doc("spec", "spec", "pm", "44444444", "requirement@33333333", "x\n")
    )
    _write(
        artifacts / "design.md",
        _doc(
            "design",
            "design",
            "architect",
            "55555555",
            "spec@44444444",
            "## 1. 架构总览\nx\n## 1.2 子模块\ny\n",
        ),
    )
    _write(
        artifacts / "test.md",
        _doc("test", "test", "tester", "66666666", "spec@44444444", "### TC-01\n"),
    )
    _write(
        artifacts / "task.md",
        _doc(
            "task",
            "task",
            "planner",
            "77777777",
            "design@55555555, test@66666666",
            "## Phase 1\n\n- [ ] T1.1 x <!-- id: T1.1; kind: coding; deps: -; "
            "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n",
        ),
    )
    _write(
        artifacts / "review" / "T1.1.md",
        _doc(
            "review-t1-1", "review", "reviewer", "88888888", "task@77777777, test@66666666", "x\n"
        ).replace("---\n\nx\n", "task_id: T1.1\nattempt: 1\n---\n\nx\n"),
    )
    project = root / "project"
    project.mkdir()
    _git(project, "init", "-q")
    _write(project / "src" / "app.py", "value = 1\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "base")
    _write(project / "src" / "app.py", "value = 2\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "change")
    commit = _git(project, "rev-parse", "HEAD")
    _write(
        root / "state.json",
        json.dumps(
            {"tasks": [{"id": "T1.1"}], "tickets": [{"id": "T1.1-a1-N_code"}]},
            ensure_ascii=False,
        ),
    )
    entry = {
        "seq": 1,
        "ts": "2026-12-20T00:00:00Z",
        "task_id": "T1.1",
        "ticket_id": "T1.1-a1-N_code",
        "attempt": 1,
        "agent_role": "coder",
        "status": "SUCCESS",
        "files_modified": [{"path": "src/app.py", "change": "modified"}],
        "reason": "design §1; TC-01",
        "commit": commit,
        "source": "code",
    }
    _write(artifacts / "changelog.ndjson", json.dumps(entry, ensure_ascii=False) + "\n")
    return root


def test_valid_changelog_state_and_diff(tmp_path: Path):
    root = _run(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert check_refs(root) == []
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def _rmtree(path: Path) -> None:
    def onerror(func: Callable[..., object], failed: str, _exc: BaseException) -> None:
        os.chmod(failed, 0o700)
        func(failed)

    shutil.rmtree(path, onexc=onerror)


def test_unknown_task_commit_and_files_mismatch(tmp_path: Path):
    root = _run(tmp_path)
    changelog = root / "artifacts" / "changelog.ndjson"
    entry = json.loads(changelog.read_text(encoding="utf-8"))
    entry["task_id"] = "GHOST"
    entry["commit"] = "0" * 40
    changelog.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    findings = check_refs(root)
    assert len([f for f in findings if f["file"] == "artifacts/changelog.ndjson"]) >= 2
    root2 = _run(tmp_path / "files")
    changelog2 = root2 / "artifacts" / "changelog.ndjson"
    entry2 = json.loads(changelog2.read_text(encoding="utf-8"))
    entry2["files_modified"] = [{"path": "src/other.py", "change": "modified"}]
    changelog2.write_text(json.dumps(entry2) + "\n", encoding="utf-8")
    assert any(f["file"] == "artifacts/changelog.ndjson" for f in check_refs(root2))


def test_missing_state_or_project_reports_without_crash(tmp_path: Path):
    root = _run(tmp_path)
    (root / "state.json").unlink()
    findings = check_refs(root)
    assert findings
    root2 = _run(tmp_path / "second")
    _rmtree(root2 / "project")
    findings2 = check_refs(root2)
    assert any(f["file"] == "artifacts/changelog.ndjson" for f in findings2)


def test_legacy_artifacts_only_without_state_project_returns_empty(tmp_path: Path):
    root = _run(tmp_path)
    (root / "state.json").unlink()
    _rmtree(root / "project")
    assert check_refs(root) == []
