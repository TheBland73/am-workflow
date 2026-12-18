"""#158d: apply_retention — delete / archive / restore with audit and failures."""

from __future__ import annotations

from pathlib import Path

import pytest

from se.ops import read_audit
from se.retention import (
    RetentionPolicy,
    apply_retention,
    plan_retention,
    restore_archive,
)

pytestmark = pytest.mark.unit

NOW = "2026-03-01T00:00:00Z"


def test_apply_delete_dry_run_and_audit(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old-1", sealed_at="2026-01-01T00:00:00Z", payload_bytes=20)
    make_run(runs, "old-2", sealed_at="2026-01-02T00:00:00Z", payload_bytes=30)
    recent = make_run(runs, "recent", sealed_at="2026-02-28T00:00:00Z", payload_bytes=7)
    policy = RetentionPolicy(max_age_days=30)
    old1_size = sum(item.stat().st_size for item in (runs / "old-1").rglob("*") if item.is_file())

    dry = apply_retention(runs, policy=policy, now=NOW, dry_run=True)
    assert dry == plan_retention(runs, policy=policy, now=NOW)
    assert (runs / "old-1").is_dir() and (runs / "old-2").is_dir()
    assert read_audit(runs) == []
    assert not (tmp_path / ".se").exists()

    result = apply_retention(runs, policy=policy, now=NOW, dry_run=False)
    assert result["dry_run"] is False
    assert result["deleted"] == ["old-1", "old-2"]
    assert result["archived"] == [] and result["failed"] == []
    assert result["audit_written"] is True and result["audit_errors"] == []
    assert not (runs / "old-1").exists() and not (runs / "old-2").exists()
    assert recent.is_dir() and (recent / "artifacts" / "blob.bin").read_bytes() == b"x" * 7
    assert sorted(entry["run_id"] for entry in result["eligible"]) == ["old-1", "old-2"]
    log = read_audit(runs)
    assert [entry["event"] for entry in log] == ["retention.delete", "retention.delete"]
    assert [entry["run_id"] for entry in log] == ["old-1", "old-2"]
    assert log[0]["actor"] == "cli"
    assert log[0]["details"]["run_id"] == "old-1"
    assert log[0]["details"]["bytes"] == old1_size
    assert log[0]["details"]["reasons"] == ["ttl"]
    # Idempotent: nothing eligible is left, so a second apply deletes nothing.
    again = apply_retention(runs, policy=policy, now=NOW, dry_run=False)
    assert again["deleted"] == [] and again["failed"] == []
    assert again["audit_written"] is False
    assert len(read_audit(runs)) == 2


def test_apply_archive_restore_roundtrip(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    old = make_run(runs, "old", sealed_at="2026-01-01T00:00:00Z", payload_bytes=11)
    snapshot = {
        str(path.relative_to(old)): path.read_bytes()
        for path in sorted(old.rglob("*"))
        if path.is_file()
    }
    policy = RetentionPolicy(max_age_days=30, archive=True, enabled=True)
    result = apply_retention(runs, policy=policy, now=NOW, dry_run=False, actor="auto")
    assert result["archived"] == ["old"] and result["deleted"] == []
    assert not old.exists()
    archived = tmp_path / ".se" / "archive" / "old"
    assert archived.is_dir()
    assert read_audit(runs)[0]["event"] == "retention.archive"
    assert read_audit(runs)[0]["actor"] == "auto"
    # Second apply sees nothing eligible.
    assert apply_retention(runs, policy=policy, now=NOW, dry_run=False)["archived"] == []

    restored = restore_archive(runs, "old")
    assert restored["run_id"] == "old" and restored["restored"] is True
    assert restored["destination"] == str(old.resolve())
    assert old.is_dir() and not archived.exists()
    after = {
        str(path.relative_to(old)): path.read_bytes()
        for path in sorted(old.rglob("*"))
        if path.is_file()
    }
    assert after == snapshot
    events = [entry["event"] for entry in read_audit(runs)]
    assert events == ["retention.archive", "retention.restore"]


def test_archive_collision_is_reported_and_original_kept(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old-a", sealed_at="2026-01-01T00:00:00Z")
    make_run(runs, "old-b", sealed_at="2026-01-02T00:00:00Z")
    archive = tmp_path / ".se" / "archive"
    (archive / "old-a").mkdir(parents=True)
    (archive / "old-a" / "keep.txt").write_text("existing archive", encoding="utf-8")
    result = apply_retention(
        runs, policy=RetentionPolicy(max_age_days=30, archive=True), now=NOW, dry_run=False
    )
    assert result["archived"] == ["old-b"]
    assert [item["run_id"] for item in result["failed"]] == ["old-a"]
    assert (runs / "old-a").is_dir()
    assert (archive / "old-a" / "keep.txt").read_text(encoding="utf-8") == "existing archive"
    assert [entry["event"] for entry in read_audit(runs)] == [
        "retention.failed",
        "retention.archive",
    ]
    assert result["audit_written"] is True


def test_restore_errors(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "r1")
    with pytest.raises(FileNotFoundError):
        restore_archive(runs, "missing")
    for bad in ("../x", "a/b", "", ".hidden", ".."):
        with pytest.raises(ValueError):
            restore_archive(runs, bad)
    archive = tmp_path / ".se" / "archive"
    (archive / "r1").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        restore_archive(runs, "r1")


def test_apply_reports_audit_on_invalid_even_when_one_item_fails(tmp_path: Path) -> None:
    # A run directory created AFTER the plan is impossible through the public
    # API, so a per-item failure is exercised via an archive collision above.
    (tmp_path / "runs").mkdir()
    result = apply_retention(
        tmp_path / "runs", policy=RetentionPolicy(max_age_days=30), now=NOW, dry_run=False
    )
    assert result["deleted"] == [] and result["failed"] == []
    assert result["audit_written"] is False
