"""Unit tests for ``Sealer`` and ``se seal`` through public roots."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from se.cli import main
from se.orchestrator import Sealer

pytestmark = pytest.mark.unit

DOC_ORDER = ("discussion", "proposal", "requirement", "spec", "design", "test", "task")
DEPS = {
    "discussion": (),
    "proposal": ("discussion",),
    "requirement": ("proposal", "discussion"),
    "spec": ("requirement",),
    "design": ("spec",),
    "test": ("spec",),
    "task": ("design", "test"),
}


def _lines(stem: str, status: str, versions: dict[str, str]) -> list[str]:
    depends = ", ".join(f"{name}@{versions[name]}" for name in DEPS[stem])
    return [
        "---",
        f"doc_id: {stem}",
        f"type: {stem}",
        f"doc_status: {status}",
        "version: 12345678",
        f"depends_on: [{depends}]",
        "author_role: pm",
        "created_at: 2026-12-20T00:00:00Z",
        "---",
        "",
        f"## {stem}",
    ]


def _run(tmp_path: Path, *, status: str = "completed") -> Path:
    root = tmp_path / "runs" / "run-61"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    versions = {stem: "12345678" for stem in DOC_ORDER}
    for stem in DOC_ORDER:
        lines = _lines(stem, "approved", versions)
        (artifacts / f"{stem}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (artifacts / "changelog.ndjson").write_text(
        json.dumps(
            {
                "seq": 1,
                "ts": "2026-12-20T00:00:00Z",
                "task_id": "T1.1",
                "ticket_id": "T1.1-a1-N_code",
                "attempt": 1,
                "agent_role": "coder",
                "status": "SUCCESS",
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "reason": "TC-01",
                "commit": "abc123",
                "source": "code",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "state.json").write_text(
        json.dumps({"run_id": "run-61", "status": status}), encoding="utf-8"
    )
    (root / "manifest.json").write_text(
        json.dumps({"run_id": "run-61", "sealed_at": None}), encoding="utf-8"
    )
    return root


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_sealer_freezes_docs_generates_changelog_and_is_idempotent(tmp_path: Path):
    root = _run(tmp_path)
    sealed_at = Sealer(root).seal()
    assert sealed_at
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sealed_at"] == sealed_at
    for stem in DOC_ORDER:
        text = (root / "artifacts" / f"{stem}.md").read_text(encoding="utf-8")
        assert "doc_status: frozen" in text
        version = next(line for line in text.splitlines() if line.startswith("version:")).split()[1]
        assert re.fullmatch(r"[0-9a-f]{8}", version)
    changelog = root / "artifacts" / "CHANGELOG.md"
    assert changelog.is_file()
    assert "## [run-61]" in changelog.read_text(encoding="utf-8")

    before = _snapshot(root)
    assert Sealer(root).seal() == sealed_at
    assert _snapshot(root) == before


def test_sealer_errors_do_not_modify_run(tmp_path: Path):
    root = _run(tmp_path, status="running")
    before = _snapshot(root)
    with pytest.raises(ValueError):
        Sealer(root).seal()
    assert _snapshot(root) == before
    (root / "manifest.json").write_text("{broken", encoding="utf-8")
    before = _snapshot(root)
    with pytest.raises(ValueError):
        Sealer(root).seal()
    assert _snapshot(root) == before


def test_sealer_preserves_non_contract_trailing_whitespace(tmp_path: Path):
    root = _run(tmp_path)
    proposal = root / "artifacts" / "proposal.md"
    proposal.write_text(proposal.read_text(encoding="utf-8") + "line  \n", encoding="utf-8")
    Sealer(root).seal()
    assert "line  " in proposal.read_text(encoding="utf-8").splitlines()


def test_cli_seal_success_and_invalid_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    _run(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["seal", "run-61"]) == 0
    assert "run-61" in capsys.readouterr().out
    assert json.loads((tmp_path / "runs" / "run-61" / "manifest.json").read_text())["sealed_at"]
    assert main(["seal", "../escape"]) == 1
    assert capsys.readouterr().err.strip()
