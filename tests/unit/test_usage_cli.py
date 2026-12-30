"""157d: ``se usage show/export/prune`` CLI, summary fallback and retention pruning."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import se.usage as usage
from se.cli import main

pytestmark = pytest.mark.unit


def _report(**overrides: Any) -> dict[str, Any]:
    base = {
        "reporter": "pi",
        "harness": "pi",
        "model": "deepseek-flash",
        "tokens": {"input": 100, "output": 20, "cache_read": 5, "cache_write": 0, "total": 125},
        "cost": {"usd": 0.012345, "source": "reported"},
        "requests": 2,
        "tool_calls": {"total": 3, "errors": 1, "by_name": {"read": 2, "bash": 1}},
    }
    base.update(overrides)
    return base


def _ticket() -> dict[str, Any]:
    return {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }


def _build_run(
    runs_dir: Path,
    name: str,
    *,
    recorded_at: str = "2026-12-18T00:00:00Z",
    sealed: bool = True,
    days: int = 30,
    with_usage: bool = True,
    report: dict[str, Any] | None = None,
) -> Path:
    run = runs_dir / name
    run.mkdir(parents=True, exist_ok=True)
    manifest = {
        "run_id": name,
        "sealed_at": "2026-12-18T00:00:00Z" if sealed else None,
        "config": {"usage": {"enabled": True, "retention_days": days}},
    }
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if with_usage:
        usage.record_usage(
            run,
            ticket=_ticket(),
            outcome={"usage": report if report is not None else _report()},
            duration_ms=1234,
            recorded_at=recorded_at,
            retention_days=days,
        )
    return run


def _stdout(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


# --------------------------------------------------------------------------- #
# show
# --------------------------------------------------------------------------- #


def test_show_json_matches_summary_and_accepts_run_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    run = _build_run(runs, "run-a")
    code = main(["usage", "show", "--run", "run-a", "--runs-dir", str(runs), "--json"])
    assert code == 0
    out = capsys.readouterr().out
    assert out.endswith("\n") and out.count("\n") == 1
    shown = json.loads(out)
    assert shown == usage.load_usage_summary(run)
    assert shown["totals"]["tokens"]["total"] == 125
    assert shown["totals"]["cost_usd"] == 0.012345


def test_show_accepts_a_run_directory_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _build_run(tmp_path / "runs", "run-a")
    code = main(["usage", "show", "--run", str(run), "--json"])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == "run-a"


def test_show_human_summary_has_required_metrics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _build_run(tmp_path / "runs", "run-a")
    code = main(["usage", "show", "--run", str(run)])
    assert code == 0
    out = capsys.readouterr().out
    for needle in (
        "tokens:",
        "input=100",
        "output=20",
        "cache_read=5",
        "cache_write=0",
        "total=125",
        "USD 0.012345",
        "requests: 2",
        "tool_calls: total=3 errors=1",
        "read=2",
        "bash=1",
        "retention: 30 天",
        "expires_at",
        "by_executor:",
        "by_harness:",
        "by_ticket:",
        "T1.1-a1-N_code",
        "duration_ms: 1234",
    ):
        assert needle in out, needle


def test_show_cost_unreported_is_not_shown_as_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _report(cost={"usd": None, "source": "none"}, reporter="dsh", harness="dsh")
    run = _build_run(tmp_path / "runs", "run-a", report=report)
    assert main(["usage", "show", "--run", str(run)]) == 0
    out = capsys.readouterr().out
    assert "未上报" in out
    assert "USD 0.000000" not in out


def test_show_unavailable_run_is_explicit_and_exit_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _build_run(tmp_path / "runs", "run-a", with_usage=False)
    code = main(["usage", "show", "--run", str(run)])
    assert code == 0
    out = _stdout(capsys)
    assert "无 usage 记录" in out
    assert "Traceback" not in out


def test_show_missing_run_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["usage", "show", "--run", str(tmp_path / "nope")])
    assert code == 1
    captured = capsys.readouterr()
    assert "找不到 run" in captured.err
    assert captured.out == ""
    assert "Traceback" not in captured.err


def test_show_recomputes_when_summary_is_missing_corrupt_or_stale(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    run = _build_run(runs, "run-a")
    summary_path = run / "usage.json"
    fresh = usage.summarize_usage(
        usage.load_usage(run), run_id="run-a", generated_at="2026-12-18T00:00:00Z"
    )

    summary_path.write_text("{corrupt", encoding="utf-8")
    assert main(["usage", "show", "--run", str(run), "--json"]) == 0
    resummarized = json.loads(capsys.readouterr().out)
    assert resummarized["records"] == 1
    assert resummarized["totals"]["tokens"] == fresh["totals"]["tokens"]

    stale = dict(fresh)
    stale["records"] = 0
    stale["reported_records"] = 0
    summary_path.write_text(json.dumps(stale), encoding="utf-8")
    assert main(["usage", "show", "--run", str(run), "--json"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["records"] == 1
    assert again["totals"]["tokens"]["total"] == 125

    summary_path.unlink()
    assert main(["usage", "show", "--run", str(run), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["records"] == 1


# --------------------------------------------------------------------------- #
# export
# --------------------------------------------------------------------------- #


def test_export_summary_is_single_line_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _build_run(tmp_path / "runs", "run-a")
    code = main(["usage", "export", "--run", str(run)])
    assert code == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert json.loads(out) == usage.load_usage_summary(run)


def test_export_records_matches_ledger(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run = _build_run(tmp_path / "runs", "run-a")
    code = main(["usage", "export", "--run", str(run), "--records"])
    assert code == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    records = [json.loads(line) for line in lines]
    assert records == usage.load_usage(run)
    assert len(records) == 1
    assert records[0]["ticket"] == "T1.1-a1-N_code"


def test_export_without_usage_is_graceful(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _build_run(tmp_path / "runs", "run-a", with_usage=False)
    assert main(["usage", "export", "--run", str(run)]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "无 usage 记录" in captured.err
    assert main(["usage", "export", "--run", str(run), "--records"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "无 usage 记录" in captured.err


# --------------------------------------------------------------------------- #
# prune
# --------------------------------------------------------------------------- #


def _prune_fixture(tmp_path: Path) -> Path:
    runs = tmp_path / "runs"
    # Always-expired (recorded year 2000) and never-expired (year 2999) runs keep
    # the CLI assertions independent of the wall clock.
    _build_run(runs, "old-sealed", recorded_at="2000-01-01T00:00:00Z", sealed=True)
    _build_run(runs, "future-sealed", recorded_at="2999-01-01T00:00:00Z", sealed=True)
    _build_run(runs, "old-unsealed", recorded_at="2000-01-01T00:00:00Z", sealed=False)
    _build_run(runs, "old-no-usage", recorded_at="2000-01-01T00:00:00Z", with_usage=False)
    (runs / "old-sealed" / "state.json").write_text('{"keep": true}', encoding="utf-8")
    (runs / "old-sealed" / "events.jsonl").write_text(
        '{"event":"run_completed"}\n', encoding="utf-8"
    )
    (runs / "old-sealed" / "artifacts").mkdir()
    (runs / "old-sealed" / "artifacts" / "spec.md").write_text("spec", encoding="utf-8")
    return runs


def test_prune_dry_run_reports_but_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = _prune_fixture(tmp_path)
    old_files = sorted(p.name for p in (runs / "old-sealed").iterdir())
    code = main(["usage", "prune", "--runs-dir", str(runs)])
    assert code == 0
    out = capsys.readouterr().out
    assert "dry-run" in out
    assert "eligible: old-sealed" in out
    assert "removed:" in out
    assert (runs / "old-sealed" / "usage.jsonl").is_file()
    assert (runs / "old-sealed" / "usage.json").is_file()
    assert sorted(p.name for p in (runs / "old-sealed").iterdir()) == old_files
    assert (runs / "future-sealed" / "usage.jsonl").is_file()


def test_prune_json_report_shape_and_dry_run_removed_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = _prune_fixture(tmp_path)
    code = main(["usage", "prune", "--runs-dir", str(runs), "--json"])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is True
    assert report["scanned"] == 4
    assert report["eligible"] == ["old-sealed"]
    assert report["removed"] == []
    reasons = {item["run"]: item["reason"] for item in report["skipped"]}
    assert reasons == {
        "future-sealed": "not-expired",
        "old-unsealed": "unsealed",
        "old-no-usage": "no-usage",
    }


def test_prune_apply_removes_only_expired_sealed_usage_sidecars(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = _prune_fixture(tmp_path)
    code = main(["usage", "prune", "--runs-dir", str(runs), "--apply", "--json"])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is False
    assert report["eligible"] == ["old-sealed"]
    assert report["removed"] == ["old-sealed"]
    assert not (runs / "old-sealed" / "usage.jsonl").exists()
    assert not (runs / "old-sealed" / "usage.json").exists()
    # Every other file of the run is untouched.
    assert (runs / "old-sealed" / "state.json").read_text(encoding="utf-8") == '{"keep": true}'
    assert (runs / "old-sealed" / "manifest.json").is_file()
    assert (runs / "old-sealed" / "artifacts" / "spec.md").read_text(encoding="utf-8") == "spec"
    # Unsealed / fresh runs keep their usage files.
    assert (runs / "old-unsealed" / "usage.jsonl").is_file()
    assert (runs / "future-sealed" / "usage.jsonl").is_file()
    # Idempotent: a second apply removes nothing.
    assert main(["usage", "prune", "--runs-dir", str(runs), "--apply", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["eligible"] == []
    assert second["removed"] == []
    assert {item["run"]: item["reason"] for item in second["skipped"]}["old-sealed"] == "no-usage"


def test_prune_days_override_changes_eligibility(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = _prune_fixture(tmp_path)
    code = main(["usage", "prune", "--runs-dir", str(runs), "--days", "1", "--json"])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["retention_days"] == 1
    assert "old-sealed" in report["eligible"]
    assert "future-sealed" not in report["eligible"]


def test_prune_missing_runs_dir_and_bad_days_are_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["usage", "prune", "--runs-dir", str(tmp_path / "nope")]) == 1
    captured = capsys.readouterr()
    assert "错误" in captured.err
    assert "Traceback" not in captured.err
    assert main(["usage", "prune", "--runs-dir", str(tmp_path), "--days", "0"]) == 2
    assert "正整数" in capsys.readouterr().err


def test_prune_usage_direct_api_respects_now_and_retention_days(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _build_run(runs, "run-a", recorded_at="2026-01-01T00:00:00Z", sealed=True, days=30)
    _build_run(runs, "run-b", recorded_at="2026-01-01T00:00:00Z", sealed=True, days=30)
    # 2026-01-15: expiry is 2026-01-31 -> nothing expired yet.
    report = usage.prune_usage(runs, now="2026-01-15T00:00:00Z", apply=False)
    assert report["eligible"] == []
    # 2026-02-01: both expired; dry-run still changes nothing.
    report = usage.prune_usage(runs, now="2026-02-01T00:00:00Z", apply=False)
    assert report["eligible"] == ["run-a", "run-b"]
    assert report["removed"] == []
    assert (runs / "run-a" / "usage.jsonl").is_file()
    # An explicit shorter retention overrides the recorded 30 days.
    report = usage.prune_usage(runs, now="2026-01-15T00:00:00Z", retention_days=7, apply=False)
    assert report["eligible"] == ["run-a", "run-b"]
    with pytest.raises(ValueError, match="retention_days"):
        usage.prune_usage(runs, retention_days=0)
    with pytest.raises(FileNotFoundError):
        usage.prune_usage(tmp_path / "nope")


def test_prune_expiry_boundary_requires_strictly_before_now(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _build_run(runs, "boundary", recorded_at="2026-01-01T00:00:00Z", sealed=True, days=30)
    # expires_at == now is not yet expired (contract wording: expires_at < now).
    at_boundary = usage.prune_usage(runs, now="2026-01-31T00:00:00Z", apply=True)
    assert at_boundary["eligible"] == []
    assert at_boundary["removed"] == []
    assert {item["run"]: item["reason"] for item in at_boundary["skipped"]} == {
        "boundary": "not-expired"
    }
    assert (runs / "boundary" / "usage.jsonl").is_file()
    assert (runs / "boundary" / "usage.json").is_file()
    after_boundary = usage.prune_usage(runs, now="2026-01-31T00:00:01Z", apply=False)
    assert after_boundary["eligible"] == ["boundary"]
    assert after_boundary["removed"] == []


def test_prune_skips_symlinked_run_directory(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    outside = tmp_path / "outside"
    target = _build_run(outside, "target", recorded_at="2000-01-01T00:00:00Z", sealed=True)
    link = runs / "linked"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable on this platform: {exc}")
    report = usage.prune_usage(runs, now="2026-12-18T00:00:00Z", apply=True)
    assert report["scanned"] == 0
    assert report["eligible"] == []
    assert report["removed"] == []
    assert report["skipped"] == []
    assert (target / "usage.jsonl").is_file()
    assert (target / "usage.json").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junction is Windows-only")
def test_prune_skips_junction_run_directory(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    outside = tmp_path / "outside"
    target = _build_run(outside, "target", recorded_at="2000-01-01T00:00:00Z", sealed=True)
    link = runs / "junction"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not link.is_junction():
        pytest.skip(f"junction creation unavailable: {completed.stderr.strip()}")
    report = usage.prune_usage(runs, now="2026-12-18T00:00:00Z", apply=True)
    assert report["scanned"] == 0
    assert report["eligible"] == []
    assert report["removed"] == []
    assert report["skipped"] == []
    assert (target / "usage.jsonl").is_file()
    assert (target / "usage.json").is_file()


def test_show_json_without_usage_keeps_stdout_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _build_run(tmp_path / "runs", "run-a", with_usage=False)
    code = main(["usage", "show", "--run", str(run), "--json"])
    assert code == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "无 usage 记录" in captured.err


def test_summary_for_run_recomputes_tampered_or_foreign_summary(tmp_path: Path) -> None:
    run = _build_run(tmp_path / "runs", "run-a")
    summary_path = run / "usage.json"
    original = json.loads(summary_path.read_text(encoding="utf-8"))

    tampered = json.loads(json.dumps(original))
    tampered["totals"]["tokens"]["total"] = 1
    tampered["totals"]["cost_usd"] = 999.0
    summary_path.write_text(json.dumps(tampered), encoding="utf-8")
    fresh = usage.summary_for_run(run)
    assert fresh is not None
    assert fresh["totals"]["tokens"]["total"] == original["totals"]["tokens"]["total"] == 125
    assert fresh["totals"]["cost_usd"] == original["totals"]["cost_usd"]

    foreign = json.loads(json.dumps(original))
    foreign["run_id"] = "some-other-run"
    summary_path.write_text(json.dumps(foreign), encoding="utf-8")
    fixed = usage.summary_for_run(run)
    assert fixed is not None and fixed["run_id"] == run.name

    # An empty ledger is consistent only with an empty summary: a records>0
    # snapshot must not be trusted when usage.jsonl is gone.
    (run / "usage.jsonl").unlink()
    summary_path.write_text(json.dumps(original), encoding="utf-8")
    assert usage.summary_for_run(run) is None


def test_prune_summary_only_respects_days_override_and_rejects_huge_days(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    run = _build_run(runs, "summary-only", recorded_at="2026-01-01T00:00:00Z", days=30)
    (run / "usage.jsonl").unlink()  # only usage.json remains
    assert usage.prune_usage(runs, now="2026-01-20T00:00:00Z", apply=False)["eligible"] == []
    override = usage.prune_usage(runs, now="2026-01-20T00:00:00Z", retention_days=7, apply=False)
    assert override["eligible"] == ["summary-only"]

    with pytest.raises(ValueError, match="retention_days"):
        usage.prune_usage(runs, retention_days=10**9)
    code = main(["usage", "prune", "--runs-dir", str(runs), "--days", "1000000000"])
    assert code == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out + captured.err
    assert "错误" in captured.err
