"""Unit tests for ``se gc`` through the public CLI entry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from se.cli import main

pytestmark = pytest.mark.unit

OLD = "2000-01-01T00:00:00Z"
FUTURE = "2099-01-01T00:00:00Z"


def _run(
    root: Path,
    run_id: str,
    *,
    sealed_at: str | None = OLD,
    status: str = "completed",
) -> Path:
    run = root / "runs" / run_id
    (run / "artifacts").mkdir(parents=True)
    (run / "targets").mkdir()
    (run / "artifacts" / "proposal.md").write_text("# proposal\n", encoding="utf-8")
    (run / "targets" / "goal.json").write_text("{}\n", encoding="utf-8")
    manifest = {"run_id": run_id, "sealed_at": sealed_at}
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run / "state.json").write_text(
        json.dumps({"run_id": run_id, "status": status}), encoding="utf-8"
    )
    return run


def test_gc_dry_run_json_plans_without_deleting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    old = _run(tmp_path, "old-1")
    _run(tmp_path, "open-1", sealed_at=None)
    monkeypatch.chdir(tmp_path)
    assert main(["gc", "--all-sealed", "--dry-run", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {"dry_run", "deleted", "skipped"}
    assert report["dry_run"] is True
    assert report["deleted"] == ["old-1"]
    assert any(item["run_id"] == "open-1" for item in report["skipped"])
    assert old.is_dir()


def test_gc_deletes_whole_sealed_run_and_keeps_unsealed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    done = _run(tmp_path, "done-1", status="completed")
    _run(tmp_path, "failed-1", status="failed")
    open_run = _run(tmp_path, "open-1", sealed_at=None)
    monkeypatch.chdir(tmp_path)
    assert main(["gc", "--all-sealed", "--yes", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is False
    assert set(report["deleted"]) == {"done-1", "failed-1"}
    assert not done.exists()
    assert open_run.is_dir()


def test_gc_missing_yes_prints_plan_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    run = _run(tmp_path, "cand-1")
    monkeypatch.chdir(tmp_path)
    assert main(["gc", "--all-sealed", "--json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["deleted"] == ["cand-1"]
    assert run.is_dir()


def test_gc_older_than_age_filter_and_invalid_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    old = _run(tmp_path, "old-1")
    future = _run(tmp_path, "future-1", sealed_at=FUTURE)
    monkeypatch.chdir(tmp_path)
    assert main(["gc", "--older-than", "1d", "--yes", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["deleted"] == ["old-1"]
    assert not old.exists()
    assert future.is_dir()
    with pytest.raises(SystemExit) as excinfo:
        main(["gc", "--older-than", "0d", "--all-sealed"])
    assert excinfo.value.code == 2


def test_gc_corrupt_run_skipped_exit_1_and_path_dotdot_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    root = tmp_path
    good = _run(root, "good-1")
    bad = _run(root, "bad-1", status="running")
    monkeypatch.chdir(root)
    assert main(["gc", "--all-sealed", "--yes", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["deleted"] == ["good-1"]
    assert not good.exists()
    assert bad.is_dir()
    assert any(item["run_id"] == "bad-1" for item in report["skipped"])
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    assert main(["gc", "--runs-dir", "../runs", "--all-sealed", "--yes"]) == 1
    assert capsys.readouterr().err.strip()
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
