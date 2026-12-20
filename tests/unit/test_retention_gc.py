"""#158e: ``se gc`` contract engine (sealed-only whole-run cleanup)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from se.ops import read_audit
from se.retention import gc_runs, parse_duration, pin_run

pytestmark = pytest.mark.unit

NOW = "2026-03-01T00:00:00Z"


def test_parse_duration() -> None:
    assert parse_duration("7d") == timedelta(days=7)
    assert parse_duration("12h") == timedelta(hours=12)
    assert parse_duration("30m") == timedelta(minutes=30)
    assert parse_duration(timedelta(minutes=2)) == timedelta(minutes=2)
    for bad in ("7", "d7", "0d", "-1d", "1.5h", "", "7w"):
        with pytest.raises(ValueError):
            parse_duration(bad)
    with pytest.raises(ValueError):
        parse_duration(timedelta(0))


def test_gc_older_than_protects_and_reports_corrupt(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old-completed", sealed_at="2026-01-01T00:00:00Z")
    make_run(runs, "old-failed", status="failed", sealed_at="2026-01-02T00:00:00Z")
    make_run(runs, "recent", sealed_at="2026-02-28T00:00:00Z")
    make_run(runs, "unsealed", sealed_at=None)
    make_run(runs, "human", tasks=[{"id": "T", "status": "NEEDS_HUMAN"}])
    make_run(runs, "pinned", sealed_at="2026-01-03T00:00:00Z")
    pin_run(runs, "pinned")
    make_run(runs, "protected", sealed_at="2026-01-04T00:00:00Z")
    make_run(runs, "corrupt", status="running", sealed_at="2026-01-05T00:00:00Z")
    make_run(runs, "badsealed", sealed_at="not-a-date")
    (runs / ".hidden").mkdir()
    audit_before = read_audit(runs)

    report = gc_runs(runs, older_than="7d", now=NOW, dry_run=True, protect=["protected"])
    assert report["dry_run"] is True
    assert report["would_delete"] == ["old-completed", "old-failed"]
    assert report["deleted"] == [] and report["failed"] == []
    # #62 contract: illegible manifest/state, bad sealed_at and non-terminal
    # sealed runs are all "corrupt" (CLI exit 1); skipped reasons stay specific.
    assert report["corrupt"] == ["badsealed", "corrupt"]
    reasons = {item["run_id"]: item["reason"] for item in report["skipped"]}
    assert reasons == {
        ".hidden": "hidden",
        "badsealed": "sealed-at-invalid",
        "corrupt": "status-not-terminal",
        "human": "needs-human",
        "pinned": "pinned",
        "protected": "protected",
        "recent": "too-recent",
        "unsealed": "unsealed",
    }
    assert (runs / "old-completed").is_dir()
    assert read_audit(runs) == audit_before

    applied = gc_runs(runs, older_than="7d", now=NOW, dry_run=False, protect=["protected"])
    assert applied["deleted"] == ["old-completed", "old-failed"]
    assert applied["would_delete"] == []
    assert not (runs / "old-completed").exists() and not (runs / "old-failed").exists()
    assert (runs / "recent").is_dir() and (runs / "corrupt").is_dir()
    events = [entry for entry in read_audit(runs) if entry["event"] == "gc.delete"]
    assert [entry["event"] for entry in events] == ["gc.delete", "gc.delete"]
    assert [entry["run_id"] for entry in events] == ["old-completed", "old-failed"]
    assert events[0]["actor"] == "cli" and "bytes" in events[0]["details"]
    assert events[0]["details"]["status"] == "completed"
    assert events[0]["details"]["sealed_at"] == "2026-01-01T00:00:00Z"
    assert events[1]["details"]["status"] == "failed"
    # Idempotent: the already deleted runs are not planned again.
    again = gc_runs(runs, older_than="7d", now=NOW, dry_run=True, protect=["protected"])
    assert again["would_delete"] == []


def test_gc_all_sealed_never_deletes_unsealed(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "sealed-done", sealed_at="2026-01-01T00:00:00Z")
    make_run(runs, "sealed-failed", status="failed", sealed_at="2026-01-01T00:00:00Z")
    make_run(runs, "unsealed", sealed_at=None)
    make_run(runs, "missing-seal", sealed_at=None)
    report = gc_runs(runs, all_sealed=True, now=NOW, dry_run=True)
    assert sorted(report["would_delete"]) == ["sealed-done", "sealed-failed"]
    reasons = {item["run_id"]: item["reason"] for item in report["skipped"]}
    assert reasons == {"missing-seal": "unsealed", "unsealed": "unsealed"}


def test_gc_argument_validation(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    with pytest.raises(ValueError):
        gc_runs(runs, now=NOW)
    with pytest.raises(ValueError):
        gc_runs(runs, older_than="1d", all_sealed=True, now=NOW)
    with pytest.raises(ValueError):
        gc_runs(runs, older_than="bad", now=NOW)
    bad_all_sealed: Any = "yes"
    with pytest.raises(TypeError):
        gc_runs(runs, all_sealed=bad_all_sealed, now=NOW)
    with pytest.raises(ValueError):
        gc_runs(runs, all_sealed=True, actor="", now=NOW)
    with pytest.raises(FileNotFoundError):
        gc_runs(tmp_path / "nope", all_sealed=True, now=NOW)


def test_gc_timedelta_and_exact_cutoff(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "exact", sealed_at="2026-02-28T00:00:00Z")
    make_run(runs, "newer", sealed_at="2026-02-28T00:00:01Z")
    report = gc_runs(runs, older_than=timedelta(days=1), now=NOW, dry_run=True)
    assert report["would_delete"] == ["exact"]
    assert {item["run_id"]: item["reason"] for item in report["skipped"]} == {"newer": "too-recent"}
