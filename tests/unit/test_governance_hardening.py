"""#158 QA hardening: Windows aliases, long paths, overflow and audit failures."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import se.budget as budget_api
from se.cli import main
from se.retention import (
    RetentionPolicy,
    apply_retention,
    gc_runs,
    list_pins,
    parse_duration,
    pin_run,
    plan_retention,
    restore_archive,
    unpin_run,
)

pytestmark = pytest.mark.unit

NOW = "2026-03-01T00:00:00Z"
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="Windows 大小写 / 尾点别名")


@WINDOWS
def test_pin_aliases_are_canonicalised_on_windows(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "run-abcdef12", sealed_at="2000-01-01T00:00:00Z")
    record = pin_run(runs, "RUN-ABCDEF12", reason="keep", now="2026-01-01T00:00:00Z")
    assert record["run_id"] == "run-abcdef12"
    assert list(list_pins(runs)) == ["run-abcdef12"]
    policy = RetentionPolicy(max_age_days=1)
    plan = plan_retention(runs, policy=policy, now=NOW)
    assert plan["eligible"] == []
    assert {"run_id": "run-abcdef12", "reason": "pinned"} in plan["skipped"]
    result = apply_retention(runs, policy=policy, now=NOW, dry_run=False)
    assert result["deleted"] == [] and (runs / "run-abcdef12").is_dir()

    # Trailing-dot alias is also canonicalised (and is idempotent for the pin).
    assert pin_run(runs, "run-abcdef12.", reason="dot")["run_id"] == "run-abcdef12"
    assert list(list_pins(runs)) == ["run-abcdef12"]
    assert unpin_run(runs, "Run-Abcdef12") is True
    assert list_pins(runs) == {}

    # protect also matches Windows aliases; gc respects pinned aliases too.
    plan2 = plan_retention(runs, policy=policy, now=NOW, protect=["RUN-ABCDEF12"])
    assert plan2["eligible"] == []
    assert {"run_id": "run-abcdef12", "reason": "protected"} in plan2["skipped"]
    pin_run(runs, "RUN-ABCDEF12")
    assert gc_runs(runs, all_sealed=True, now=NOW, dry_run=True)["would_delete"] == []

    # A legacy mis-cased pins key still protects the real directory.
    pin_file = tmp_path / ".se" / "pins.json"
    legacy = json.loads(pin_file.read_text(encoding="utf-8"))
    pins = legacy["pins"]
    legacy["pins"] = {"RUN-ABCDEF12": next(iter(pins.values()))}
    pin_file.write_text(json.dumps(legacy), encoding="utf-8")
    assert plan_retention(runs, policy=policy, now=NOW)["eligible"] == []
    assert gc_runs(runs, all_sealed=True, now=NOW, dry_run=True)["would_delete"] == []


@WINDOWS
def test_restore_archive_accepts_windows_alias(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    archived = tmp_path / ".se" / "archive" / "archived-run"
    archived.mkdir(parents=True)
    (archived / "manifest.json").write_text("{}", encoding="utf-8")
    result = restore_archive(runs, "ARCHIVED-RUN")
    assert result["run_id"] == "archived-run"
    assert (runs / "archived-run").is_dir() and not archived.exists()


@WINDOWS
def test_long_path_run_is_measured_and_deleted(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    run = make_run(runs, "long-run", sealed_at="2000-01-01T00:00:00Z")
    payload_size = 5000
    base = "\\\\?\\" + str(run / "artifacts")
    current = base
    for index in range(12):
        current += "\\" + ("d" * 35 + f"{index:02d}")
    os.makedirs(current, exist_ok=True)
    target = current + "\\payload.bin"
    assert len(target) > 260
    with open(target, "wb") as handle:
        handle.write(b"x" * payload_size)
    base_size = sum(
        (run / name).stat().st_size for name in ("manifest.json", "state.json", "events.jsonl")
    )
    plan = plan_retention(runs, policy=RetentionPolicy(max_age_days=1), now=NOW)
    assert [entry["run_id"] for entry in plan["eligible"]] == ["long-run"]
    assert plan["eligible"][0]["bytes"] == base_size + payload_size
    assert plan["totals"]["bytes"] == base_size + payload_size
    applied = apply_retention(runs, policy=RetentionPolicy(max_age_days=1), now=NOW, dry_run=False)
    assert applied["deleted"] == ["long-run"] and applied["failed"] == []
    assert not run.exists()


@WINDOWS
def test_long_path_gc_delete(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    run = make_run(runs, "long-gc", sealed_at="2000-01-01T00:00:00Z")
    current = "\\\\?\\" + str(run / "artifacts")
    for index in range(12):
        current += "\\" + ("e" * 35 + f"{index:02d}")
    os.makedirs(current, exist_ok=True)
    with open(current + "\\blob.bin", "wb") as handle:
        handle.write(b"y" * 1024)
    report = gc_runs(runs, all_sealed=True, now=NOW, dry_run=False)
    assert report["deleted"] == ["long-gc"] and report["failed"] == []
    assert not run.exists()


def test_gc_older_than_overflow_is_a_value_error(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    for raw in ("800000d", "999999999999d"):
        with pytest.raises(ValueError, match="older_than"):
            parse_duration(raw)
    with pytest.raises(ValueError, match="older_than"):
        gc_runs(runs, older_than="800000d", now=NOW)
    with pytest.raises(ValueError, match="older_than"):
        gc_runs(runs, older_than="1d", now="0001-01-01T00:00:00Z")


def test_gc_overflow_cli_is_single_line_error(tmp_path: Path, capsys) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    # #62 CLI contract: invalid/over-long --older-than is an argparse error (exit 2).
    with pytest.raises(SystemExit) as excinfo:
        main(["gc", "--runs-dir", str(runs), "--older-than", "800000d", "--dry-run"])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert "36500" in captured.err and "Traceback" not in captured.err + captured.out
    assert captured.out == ""


def test_gc_audit_failure_is_reported_as_failure(tmp_path: Path, make_run, capsys) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old", sealed_at="2000-01-01T00:00:00Z")
    # Block only the audit log (as a directory): pins.json stays readable on every
    # platform, so gc deletes the run and then fails to append its audit event.
    se_dir = tmp_path / ".se"
    se_dir.mkdir()
    (se_dir / "audit.jsonl").mkdir()
    code = main(["gc", "--runs-dir", str(runs), "--all-sealed", "--yes", "--json"])
    assert code == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert set(report) == {"dry_run", "deleted", "skipped"}
    assert report["deleted"] == ["old"]
    assert "审计写入失败" in captured.err
    assert not (runs / "old").exists()


def test_budget_huge_tokens_ratio_is_finite(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    budget_api.record_spend(runs, run_id="r", ticket_id="t", role="coder", tokens=10**400)
    status = budget_api.evaluate_budget(
        runs, policy=budget_api.BudgetPolicy(enabled=True, run_tokens=1), run_id="r"
    )
    assert status["exceeded"] is True
    breach = next(
        item for item in status["breaches"] if item["scope"] == "run" and item["metric"] == "tokens"
    )
    assert isinstance(breach["ratio"], float) and breach["ratio"] > 1e300
    assert "ratio=" in budget_api.render_budget_status(status)
