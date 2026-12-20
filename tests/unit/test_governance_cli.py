"""#158f/#158i: governance CLI (gc / retention / budget) + reconciliation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import se.budget as budget_api
from se.cli import main
from se.ops import read_audit
from se.retention import list_pins

pytestmark = pytest.mark.unit


def _cfg(tmp_path: Path, body: str = "") -> Path:
    path = tmp_path / "se.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_gc_cli_contract_and_exit_codes(tmp_path: Path, make_run, capsys) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "old", sealed_at="2000-01-01T00:00:00Z")
    make_run(runs, "recent", sealed_at="2999-01-01T00:00:00Z")

    dry = main(["gc", "--runs-dir", str(runs), "--older-than", "7d", "--dry-run", "--json"])
    assert dry == 0
    out = json.loads(capsys.readouterr().out)
    # #62 contract: exactly three keys; in preview `deleted` is the plan.
    assert set(out) == {"dry_run", "deleted", "skipped"}
    assert out["dry_run"] is True and out["deleted"] == ["old"]
    assert {item["run_id"]: item["reason"] for item in out["skipped"]} == {"recent": "too-recent"}
    assert (runs / "old").is_dir()
    assert read_audit(runs) == []

    # Missing --yes: prints the plan, exits 2, deletes nothing.
    no_yes = main(["gc", "--runs-dir", str(runs), "--older-than", "7d", "--json"])
    assert no_yes == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True and payload["deleted"] == ["old"]
    assert (runs / "old").is_dir()

    applied = main(["gc", "--runs-dir", str(runs), "--older-than", "7d", "--yes", "--json"])
    assert applied == 0
    result = json.loads(capsys.readouterr().out)
    assert set(result) == {"dry_run", "deleted", "skipped"}
    assert result["dry_run"] is False and result["deleted"] == ["old"]
    assert not (runs / "old").exists() and (runs / "recent").is_dir()
    assert [entry["event"] for entry in read_audit(runs)] == ["gc.delete"]

    # Corrupt sealed run (state not terminal) -> exit code 1, not deleted.
    make_run(runs, "corrupt", status="running", sealed_at="2000-01-01T00:00:00Z")
    corrupt = main(["gc", "--runs-dir", str(runs), "--older-than", "7d", "--dry-run", "--json"])
    assert corrupt == 1
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {"dry_run", "deleted", "skipped"}
    assert "corrupt" not in report["deleted"]
    assert {item["run_id"]: item["reason"] for item in report["skipped"]}["corrupt"] == (
        "status-not-terminal"
    )

    # --older-than and --all-sealed are mutually exclusive (argparse exit 2).
    with pytest.raises(SystemExit) as excinfo:
        main(["gc", "--runs-dir", str(runs), "--older-than", "7d", "--all-sealed"])
    assert excinfo.value.code == 2

    # Missing runs dir -> single-line error, exit 1, no traceback.
    code = main(["gc", "--runs-dir", str(tmp_path / "nope"), "--all-sealed", "--dry-run"])
    captured = capsys.readouterr()
    assert code == 1
    assert "错误" in captured.err and "Traceback" not in captured.err + captured.out


def test_retention_cli_plan_apply_pin_restore_audit(tmp_path: Path, make_run, capsys) -> None:
    runs = tmp_path / "runs"
    old = make_run(runs, "old", sealed_at="2000-01-01T00:00:00Z", payload_bytes=10)
    make_run(runs, "new", sealed_at="2999-01-01T00:00:00Z")
    cfg = _cfg(
        tmp_path,
        "[retention]\nmax_age_days = 30\nkeep_recent = 0\n",
    )
    base = ["--runs-dir", str(runs), "--config", str(cfg)]

    assert main(["retention", "plan", *base, "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [entry["run_id"] for entry in plan["eligible"]] == ["old"]

    assert main(["retention", "apply", *base, "--json"]) == 2
    json.loads(capsys.readouterr().out)
    assert old.is_dir()

    assert main(["retention", "apply", *base, "--yes", "--json"]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["deleted"] == ["old"] and applied["dry_run"] is False
    assert not old.exists() and (runs / "new").is_dir()

    # pin/unpin/pins
    assert main(["retention", "pin", "new", "--reason", "keep", *base]) == 0
    assert "已标记保留" in capsys.readouterr().out
    assert "new" in list_pins(runs) and list_pins(runs)["new"]["reason"] == "keep"
    assert main(["retention", "pins", *base, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["new"]["reason"] == "keep"
    assert main(["retention", "unpin", "new", *base]) == 0
    assert "已取消保留" in capsys.readouterr().out
    assert list_pins(runs) == {}

    # archive + restore
    archive_cfg = _cfg(
        tmp_path,
        "[retention]\nmax_age_days = 30\narchive = true\n",
    )
    archive_base = ["--runs-dir", str(runs), "--config", str(archive_cfg)]
    make_run(runs, "old2", sealed_at="2000-01-01T00:00:00Z")
    assert main(["retention", "apply", *archive_base, "--yes", "--json"]) == 0
    archived = json.loads(capsys.readouterr().out)
    assert archived["archived"] == ["old2"]
    assert (tmp_path / ".se" / "archive" / "old2").is_dir()
    assert main(["retention", "restore", "old2", *archive_base]) == 0
    assert "已恢复归档" in capsys.readouterr().out
    assert (runs / "old2").is_dir()
    assert not (tmp_path / ".se" / "archive" / "old2").exists()

    # audit: includes apply + pin + unpin + archive + restore events
    assert main(["retention", "audit", *base, "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    events = [row["event"] for row in rows]
    assert "retention.delete" in events and "retention.pin" in events
    assert "retention.restore" in events
    assert main(["retention", "audit", *base, "--limit", "1", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1

    # error path: pin missing run -> exit 1, single-line error
    code = main(["retention", "pin", "missing", *base])
    captured = capsys.readouterr()
    assert code == 1 and "错误" in captured.err and "Traceback" not in captured.err


def test_budget_cli_status_ledger_reconcile(tmp_path: Path, make_run, capsys) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "r1")
    cfg = _cfg(
        tmp_path,
        "[budget]\nenabled = true\non_exceed = 'warn'\nwarn_percent = 80\nrun_tokens = 100\n",
    )
    base = ["--runs-dir", str(runs), "--config", str(cfg)]
    budget_api.record_spend(
        runs, run_id="r1", ticket_id="t1", role="coder", tokens=80, cost_usd=0.5, provider="openai"
    )
    budget_api.record_spend(
        runs, run_id="r1", ticket_id="t2", role="coder", tokens=20, cost_usd=0.25, provider="openai"
    )

    assert main(["budget", "status", "--run", "r1", *base, "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["run"]["tokens"] == 100 and status["exceeded"] is True
    assert any(b["scope"] == "run" and b["state"] == "exceeded" for b in status["breaches"])
    assert main(["budget", "status", "--run", "r1", *base]) == 0
    human = capsys.readouterr().out
    assert "budget" in human and "exceeded" in human

    assert main(["budget", "ledger", *base, "--json"]) == 0
    ledger = json.loads(capsys.readouterr().out)
    assert [entry["tokens"] for entry in ledger] == [80, 20]
    assert main(["budget", "ledger", "--run", "nope", *base, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    statement = tmp_path / "bill.jsonl"
    statement.write_text(
        json.dumps({"provider": "openai", "tokens": 100, "cost_usd": 0.75}) + "\n",
        encoding="utf-8",
    )
    assert main(["budget", "reconcile", "--statement", str(statement), *base, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["reconciled"] is True
    assert report["providers"][0]["provider"] == "openai"
    assert report["providers"][0]["token_delta"] == 0
    assert report["providers"][0]["matched"] is True
    assert any(row["event"] == "budget.reconcile" for row in read_audit(runs))

    mismatch = tmp_path / "bill-mismatch.csv"
    mismatch.write_text("provider,tokens,cost_usd\nopenai,90,0.75\n", encoding="utf-8")
    assert main(["budget", "reconcile", "--statement", str(mismatch), *base, "--json"]) == 1
    bad = json.loads(capsys.readouterr().out)
    assert bad["reconciled"] is False
    assert bad["providers"][0]["token_delta"] == -10

    # invalid statement -> exit 1, single-line error, no traceback
    broken = tmp_path / "broken.jsonl"
    broken.write_text('{"provider": ""}\n', encoding="utf-8")
    code = main(["budget", "reconcile", "--statement", str(broken), *base])
    captured = capsys.readouterr()
    assert code == 1 and "错误" in captured.err and "Traceback" not in captured.err + captured.out


def test_reconcile_custom_adapter_and_csv(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    budget_api.record_spend(
        runs, run_id="r1", ticket_id="t1", role="coder", tokens=12, cost_usd=0.5, provider="acme"
    )
    adapter = lambda path: [{"provider": "acme", "tokens": 12, "cost_usd": 0.5}]  # noqa: E731
    report = budget_api.reconcile_statement(
        runs, tmp_path / "anything.txt", adapter=adapter, actor="cli"
    )
    assert report["reconciled"] is True
    csv_path = tmp_path / "bill.csv"
    csv_path.write_text("provider,tokens,cost_usd\nacme,12,0.5\n", encoding="utf-8")
    assert budget_api.reconcile_statement(runs, csv_path)["reconciled"] is True
    jsonl = tmp_path / "bill.jsonl"
    jsonl.write_text('{"provider": "acme", "tokens": 12, "cost_usd": 0.5}\n', encoding="utf-8")
    assert budget_api.reconcile_statement(runs, jsonl)["reconciled"] is True
    # ledger provider with unknown cost cannot be fully reconciled
    budget_api.record_spend(
        runs, run_id="r1", ticket_id="t2", role="coder", tokens=0, cost_usd=None, provider="acme"
    )
    report2 = budget_api.reconcile_statement(runs, csv_path)
    assert report2["reconciled"] is False
    assert report2["providers"][0]["ledger_cost_unknown_records"] == 1
    assert report2["providers"][0]["matched"] is False
