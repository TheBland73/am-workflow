"""Unit tests for ``se.contracts.check_vocab`` (spec-doc-contracts §7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from se.contracts import check_vocab

pytestmark = pytest.mark.unit

PROPOSAL = """---
doc_id: proposal
type: proposal
doc_status: frozen
version: 12345678
depends_on: []
author_role: pm
created_at: 2026-12-20T00:00:00Z
---

## Context

requirement word is allowed.
"""

REVIEW = """---
doc_id: review-t1-1
type: review
doc_status: approved
version: 12345678
depends_on: []
author_role: reviewer
created_at: 2026-12-20T00:00:00Z
task_id: t1-1
attempt: 1
---

## 结论

PASSED
"""


def _base(tmp_path: Path) -> Path:
    root = tmp_path / "run"
    artifacts = root / "artifacts"
    (artifacts / "review").mkdir(parents=True)
    (artifacts / "proposal.md").write_text(PROPOSAL, encoding="utf-8")
    (artifacts / "review" / "t1-1.md").write_text(REVIEW, encoding="utf-8")
    entry = {
        "seq": 1,
        "ts": "2026-12-20T00:00:00Z",
        "task_id": "t1-1",
        "ticket_id": "t1-1-a1-N_code",
        "attempt": 1,
        "agent_role": "coder",
        "status": "SUCCESS",
        "files_modified": [{"path": "src/a.py", "change": "created"}],
        "reason": "TC-01",
        "commit": "abc",
        "source": "code",
    }
    (artifacts / "changelog.ndjson").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return root


def test_valid_fixture_returns_empty_and_is_read_only(tmp_path: Path):
    root = _base(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert check_vocab(root) == []
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_invalid_closed_vocabularies_are_findings(tmp_path: Path):
    root = _base(tmp_path)
    proposal = root / "artifacts" / "proposal.md"
    proposal.write_text(
        proposal.read_text(encoding="utf-8")
        .replace("type: proposal", "type: unknown")
        .replace("author_role: pm", "author_role: wizard"),
        encoding="utf-8",
    )
    review = root / "artifacts" / "review" / "t1-1.md"
    review.write_text(
        review.read_text(encoding="utf-8").replace("PASSED", "MAYBE"), encoding="utf-8"
    )
    findings = check_vocab(root)
    files = {f["file"] for f in findings}
    assert "artifacts/proposal.md" in files
    assert "artifacts/review/t1-1.md" in files
    assert all(set(f) >= {"file", "rule", "path", "message"} for f in findings)


def test_forbidden_tokens_paths_and_files(tmp_path: Path):
    root = _base(tmp_path)
    artifacts = root / "artifacts"
    (artifacts / "require.md").write_text("x\n", encoding="utf-8")
    (artifacts / "outbox").mkdir()
    (artifacts / "outbox" / "result.json").write_text("{}\n", encoding="utf-8")
    proposal = artifacts / "proposal.md"
    proposal.write_text(
        proposal.read_text(encoding="utf-8") + "\n\nstale archived in_review require\n",
        encoding="utf-8",
    )
    findings = check_vocab(root)
    files = {f["file"] for f in findings}
    assert "artifacts/require.md" in files
    assert any("outbox" in f for f in files)
    assert any("forbidden" in f["message"] for f in findings)


def test_malformed_inputs_do_not_raise(tmp_path: Path):
    root = _base(tmp_path)
    (root / "artifacts" / "proposal.md").write_bytes(b"\xff\xfebad")
    (root / "artifacts" / "changelog.ndjson").write_text("{broken\n[1]\n", encoding="utf-8")
    findings = check_vocab(root)
    assert isinstance(findings, list)
    with pytest.raises((FileNotFoundError, NotADirectoryError, OSError)):
        check_vocab(tmp_path / "missing")
