"""e2e: ``[retention] enabled=true`` cleans up when ``se.run`` returns (#158f)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import se
from se.config import load_config
from se.ops import read_audit

pytestmark = pytest.mark.e2e


def _config_text(fake_harness_toml, work: Path, retention: str) -> str:
    return fake_harness_toml(work) + "\n" + retention


def test_se_run_auto_cleanup_removes_expired_and_protects_current_run(
    tmp_path: Path, fake_harness_toml, make_run
) -> None:
    runs = tmp_path / "runs"
    old = make_run(runs, "old-expired", sealed_at="2000-01-01T00:00:00Z", payload_bytes=10)
    old_size = sum(item.stat().st_size for item in old.rglob("*") if item.is_file())
    old_pinned = make_run(runs, "old-pinned", sealed_at="2000-01-02T00:00:00Z")
    # A pin created before the run must survive the automatic cleanup.
    from se.retention import pin_run

    pin_run(runs, "old-pinned", reason="keep me")
    cfg_path = tmp_path / "se.toml"
    cfg_path.write_text(
        _config_text(
            fake_harness_toml,
            tmp_path / "harness",
            "[retention]\nenabled = true\nmax_age_days = 30\n",
        ),
        encoding="utf-8",
    )
    run_dir = se.run("auto cleanup", config=load_config(cfg_path), runs_dir=runs)

    assert not old.exists()
    assert old_pinned.is_dir()
    assert run_dir.is_dir() and (run_dir / "state.json").is_file()
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["sealed_at"]
    deletes = [
        entry
        for entry in read_audit(runs)
        if entry["event"] == "retention.delete" and entry["actor"] == "auto"
    ]
    assert [entry["run_id"] for entry in deletes] == ["old-expired"]
    assert deletes[0]["details"]["bytes"] == old_size
    # The current run is never deleted by its own auto-cleanup.
    assert not any(entry["run_id"] == run_dir.name for entry in read_audit(runs))


def test_se_run_auto_cleanup_off_by_default(tmp_path: Path, fake_harness_toml, make_run) -> None:
    runs = tmp_path / "runs"
    old = make_run(runs, "old-expired", sealed_at="2000-01-01T00:00:00Z")
    cfg_path = tmp_path / "se.toml"
    cfg_path.write_text(fake_harness_toml(tmp_path / "harness") + "\n", encoding="utf-8")
    run_dir = se.run("no cleanup", config=load_config(cfg_path), runs_dir=runs)
    assert old.is_dir()
    assert run_dir.is_dir()
    assert read_audit(runs) == []
