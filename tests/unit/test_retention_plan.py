"""#158c: retention policy plan (dry-run) — protections, TTL, caps, keep_recent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from se.ops import read_audit
from se.retention import RetentionPolicy, pin_run, plan_retention

pytestmark = pytest.mark.unit

NOW = "2026-03-01T00:00:00Z"


def _by_id(report: dict) -> dict[str, dict]:
    return {entry["run_id"]: entry for entry in report["eligible"]}


def _skip_reasons(report: dict) -> dict[str, str]:
    return {entry["run_id"]: entry["reason"] for entry in report["skipped"]}


def _size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def test_plan_protects_and_is_read_only(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old-ok", payload_bytes=100)
    make_run(runs, "old-fail", status="failed", payload_bytes=50)
    make_run(runs, "unsealed", sealed_at=None)
    make_run(runs, "running", status="running")
    make_run(runs, "human", tasks=[{"id": "T1", "status": "NEEDS_HUMAN"}])
    make_run(runs, "pinned")
    pin_run(runs, "pinned", reason="keep")
    make_run(runs, "protected")
    make_run(runs, "badsealed", sealed_at="not-a-date")
    (runs / "nomanifest").mkdir()
    (runs / "nomanifest" / "state.json").write_text("{}", encoding="utf-8")
    hidden = runs / ".hidden"
    hidden.mkdir()
    (hidden / "anything.txt").write_text("x", encoding="utf-8")

    policy = RetentionPolicy(max_age_days=30, failed_max_age_days=10)
    before = {str(path): path.read_bytes() for path in sorted(runs.rglob("*")) if path.is_file()}
    audit_before = read_audit(runs)
    report = plan_retention(runs, policy=policy, now=NOW, protect=["protected"])
    after = {str(path): path.read_bytes() for path in sorted(runs.rglob("*")) if path.is_file()}
    assert before == after
    assert read_audit(runs) == audit_before

    assert report["schema_version"] == "retention-plan/1"
    assert report["dry_run"] is True
    assert report["generated_at"] == NOW
    assert report["policy"] == {
        "enabled": False,
        "max_age_days": 30,
        "failed_max_age_days": 10,
        "max_runs": 0,
        "max_bytes": 0,
        "keep_recent": 0,
        "archive": False,
    }
    assert report["scanned"] == 10
    eligible = _by_id(report)
    assert list(eligible) == ["old-fail", "old-ok"]  # oldest first, tie -> run_id
    assert eligible["old-ok"]["reasons"] == ["ttl"]
    assert eligible["old-ok"]["action"] == "delete"
    assert eligible["old-ok"]["age_days"] == 59.0
    assert eligible["old-ok"]["status"] == "completed"
    assert eligible["old-fail"]["status"] == "failed"
    old_ok_size = _size(runs / "old-ok")
    old_fail_size = _size(runs / "old-fail")
    assert eligible["old-ok"]["bytes"] == old_ok_size
    assert eligible["old-fail"]["bytes"] == old_fail_size
    reasons = _skip_reasons(report)
    assert reasons == {
        ".hidden": "hidden",
        "badsealed": "sealed-at-invalid",
        "human": "needs-human",
        "nomanifest": "manifest-unreadable",
        "pinned": "pinned",
        "protected": "protected",
        "running": "status-not-terminal",
        "unsealed": "unsealed",
    }
    assert report["scanned"] == len(report["eligible"]) + len(report["skipped"])
    totals = report["totals"]
    assert totals["runs"] == 10 and totals["eligible_runs"] == 2
    assert totals["kept_runs"] == 8 and totals["after_runs"] == 8
    assert totals["eligible_bytes"] == old_ok_size + old_fail_size
    assert totals["after_bytes"] == totals["bytes"] - old_ok_size - old_fail_size
    assert totals["over_capacity"] is False


def test_ttl_boundary_and_status_specific_ttl(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "exact-30d", sealed_at="2026-01-30T00:00:00Z")
    make_run(runs, "29d-23h", sealed_at="2026-01-30T00:00:01Z")
    make_run(runs, "failed-15d", status="failed", sealed_at="2026-02-14T00:00:00Z")
    make_run(runs, "failed-5d", status="failed", sealed_at="2026-02-24T00:00:00Z")
    policy = RetentionPolicy(max_age_days=30, failed_max_age_days=10)
    report = plan_retention(runs, policy=policy, now=NOW)
    assert sorted(_by_id(report)) == ["exact-30d", "failed-15d"]
    reasons = _skip_reasons(report)
    assert reasons["29d-23h"] == "within-ttl"
    assert reasons["failed-5d"] == "within-ttl"
    # failed_max_age_days=0 falls back to max_age_days for failed runs.
    report2 = plan_retention(runs, policy=RetentionPolicy(max_age_days=30), now=NOW)
    assert sorted(_by_id(report2)) == ["exact-30d"]
    assert _skip_reasons(report2)["failed-15d"] == "within-ttl"


def test_keep_recent_caps_and_ttl_reason_overlap(tmp_path: Path, make_run) -> None:
    # max_runs with keep_recent: newest 1 is protected, oldest 3 selected.
    runs = tmp_path / "runs"
    for index, day in enumerate((1, 2, 3, 4, 5), start=1):
        make_run(runs, f"r{index}", sealed_at=f"2026-01-0{day}T00:00:00Z", payload_bytes=100)
    report = plan_retention(runs, policy=RetentionPolicy(max_runs=2, keep_recent=1), now=NOW)
    assert sorted(_by_id(report)) == ["r1", "r2", "r3"]
    assert _by_id(report)["r1"]["reasons"] == ["max-runs"]
    reasons = _skip_reasons(report)
    assert reasons == {"r4": "retained", "r5": "kept-recent"}
    assert report["totals"]["after_runs"] == 2
    assert report["totals"]["over_capacity"] is False

    # max_bytes: 500 B total, cap 250 -> oldest 3 removed, 200 B remain.
    runs_b = tmp_path / "runs-b"
    for index, day in enumerate((1, 2, 3, 4, 5), start=1):
        make_run(runs_b, f"r{index}", sealed_at=f"2026-01-0{day}T00:00:00Z", payload_bytes=100)
    each = _size(runs_b / "r1")
    cap = 2 * each + 10  # allows exactly two runs
    report_b = plan_retention(runs_b, policy=RetentionPolicy(max_bytes=cap), now=NOW)
    assert sorted(_by_id(report_b)) == ["r1", "r2", "r3"]
    assert _by_id(report_b)["r1"]["reasons"] == ["max-bytes"]
    assert report_b["totals"]["eligible_bytes"] == 3 * each
    assert report_b["totals"]["after_bytes"] == 2 * each
    assert report_b["totals"]["over_capacity"] is False

    # TTL + max_runs overlap: the old TTL-selected run also carries max-runs.
    runs_c = tmp_path / "runs-c"
    make_run(runs_c, "old", sealed_at="2026-01-01T00:00:00Z")
    for index in range(2, 6):
        make_run(runs_c, f"new{index}", sealed_at="2026-02-20T00:00:00Z")
    report_c = plan_retention(
        runs_c,
        policy=RetentionPolicy(max_age_days=30, max_runs=2),
        now=NOW,
    )
    ids = list(_by_id(report_c))
    assert ids == ["old", "new2", "new3"]
    assert _by_id(report_c)["old"]["reasons"] == ["ttl", "max-runs"]
    assert _by_id(report_c)["new2"]["reasons"] == ["max-runs"]
    assert report_c["totals"]["after_runs"] == 2
    assert report_c["totals"]["over_capacity"] is False


def test_keep_recent_protects_newest_even_when_all_expired(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    for index, day in enumerate((1, 2, 3), start=1):
        make_run(runs, f"r{index}", sealed_at=f"2026-01-0{day}T00:00:00Z")
    report = plan_retention(runs, policy=RetentionPolicy(max_age_days=30, keep_recent=2), now=NOW)
    assert list(_by_id(report)) == ["r1"]
    assert _skip_reasons(report) == {"r2": "kept-recent", "r3": "kept-recent"}


def test_over_capacity_when_protected_runs_exceed_cap(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "a-old", sealed_at="2026-01-01T00:00:00Z", payload_bytes=10)
    make_run(runs, "b-human", tasks=[{"id": "T", "status": "NEEDS_HUMAN"}])
    make_run(runs, "c-pinned")
    pin_run(runs, "c-pinned")
    report = plan_retention(runs, policy=RetentionPolicy(max_runs=1), now=NOW)
    assert list(_by_id(report)) == ["a-old"]
    assert report["totals"]["after_runs"] == 2
    assert report["totals"]["over_capacity"] is True


def test_archive_action_and_input_errors(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old", sealed_at="2026-01-01T00:00:00Z")
    report = plan_retention(runs, policy=RetentionPolicy(max_age_days=30, archive=True), now=NOW)
    assert _by_id(report)["old"]["action"] == "archive"
    with pytest.raises(FileNotFoundError):
        plan_retention(tmp_path / "nope", policy=RetentionPolicy(), now=NOW)
    (tmp_path / "afile").write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        plan_retention(tmp_path / "afile", policy=RetentionPolicy(), now=NOW)


def test_plan_rejects_bad_now(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "r1")
    with pytest.raises(ValueError):
        plan_retention(runs, policy=RetentionPolicy(), now="not-a-time")
    bad_now: Any = 123
    with pytest.raises(TypeError):
        plan_retention(runs, policy=RetentionPolicy(), now=bad_now)
