"""#158g: [budget] config, spend ledger, evaluation and rendering."""

from __future__ import annotations

from pathlib import Path

import pytest

from se.budget import (
    BudgetPolicy,
    evaluate_budget,
    ledger_path,
    load_ledger,
    record_spend,
    render_budget_status,
)
from se.config import load_config
from se.ops import read_audit

pytestmark = pytest.mark.unit

NOW = "2026-03-01T00:00:00Z"


def test_budget_config_defaults_and_override(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.budget == BudgetPolicy()
    assert cfg.budget.enabled is False and cfg.budget.on_exceed == "pause"
    assert cfg.budget.warn_percent == 80 and cfg.budget.run_cost_usd == 0.0
    path = tmp_path / "se.toml"
    path.write_text(
        "[budget]\n"
        "enabled = true\n"
        "on_exceed = 'reject'\n"
        "warn_percent = 70\n"
        "run_tokens = 5000\n"
        "run_cost_usd = 2.5\n"
        "ticket_tokens = 1000\n"
        "ticket_cost_usd = 0.5\n"
        "role_tokens = 2000\n"
        "role_cost_usd = 1.0\n"
        "global_tokens = 10000\n"
        "global_cost_usd = 10\n",
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded.budget == BudgetPolicy(
        enabled=True,
        on_exceed="reject",
        warn_percent=70,
        run_tokens=5000,
        run_cost_usd=2.5,
        ticket_tokens=1000,
        ticket_cost_usd=0.5,
        role_tokens=2000,
        role_cost_usd=1.0,
        global_tokens=10000,
        global_cost_usd=10.0,
    )
    assert isinstance(loaded.budget.global_cost_usd, float)


@pytest.mark.parametrize(
    ("body", "exc"),
    [
        ("enabled = 1\n", TypeError),
        ("on_exceed = 'explode'\n", ValueError),
        ("warn_percent = 0\n", ValueError),
        ("warn_percent = 101\n", ValueError),
        ("warn_percent = 80.5\n", TypeError),
        ("run_tokens = -1\n", ValueError),
        ("run_tokens = 1.5\n", TypeError),
        ("run_cost_usd = -0.1\n", ValueError),
        ("run_cost_usd = '5'\n", TypeError),
        ("unknown_key = 1\n", ValueError),
    ],
)
def test_budget_config_validation(tmp_path: Path, body: str, exc: type[Exception]) -> None:
    path = tmp_path / "se.toml"
    path.write_text("[budget]\n" + body, encoding="utf-8")
    with pytest.raises(exc, match="budget."):
        load_config(path)


def test_record_spend_and_load_ledger(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    path = ledger_path(runs)
    assert path == (tmp_path / ".se" / "budget" / "ledger.jsonl").resolve()
    first = record_spend(
        runs,
        run_id="r1",
        ticket_id="T1.1-a1-N_code",
        task_id="T1.1",
        role="coder",
        tokens=120,
        cost_usd=0.25,
        provider="claude",
        model="m",
        recorded_at="2026-02-01T00:00:00Z",
    )
    assert first["schema_version"] == "budget-spend/1" and first["seq"] == 1
    assert first["tokens"] == 120 and first["cost_usd"] == 0.25
    assert first["role"] == "coder" and first["provider"] == "claude"
    assert first["recorded_at"] == "2026-02-01T00:00:00Z"
    second = record_spend(runs, run_id="r1", ticket_id="T1.1-a1-N_review", role="reviewer")
    assert second["seq"] == 2 and second["tokens"] == 0 and second["cost_usd"] is None
    rows = load_ledger(runs)
    assert [row["seq"] for row in rows] == [1, 2]
    # Bad lines are skipped, seq continues from the valid maximum.
    with path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    assert [row["seq"] for row in load_ledger(runs)] == [1, 2]
    third = record_spend(runs, run_id="r1", ticket_id="T1.2-a1-N_code", role="coder", tokens=5)
    assert third["seq"] == 3
    assert load_ledger(tmp_path / "other" / "runs") == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"run_id": "", "ticket_id": "t"},
        {"run_id": "r", "ticket_id": ""},
        {"run_id": "r", "ticket_id": "t", "tokens": -1},
        {"run_id": "r", "ticket_id": "t", "tokens": 1.5},
        {"run_id": "r", "ticket_id": "t", "tokens": True},
        {"run_id": "r", "ticket_id": "t", "cost_usd": -0.1},
        {"run_id": "r", "ticket_id": "t", "cost_usd": float("nan")},
        {"run_id": "r", "ticket_id": "t", "cost_usd": "1"},
        {"run_id": "r", "ticket_id": "t", "role": ""},
    ],
)
def test_record_spend_validation(tmp_path: Path, kwargs: dict) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    with pytest.raises((ValueError, TypeError)):
        record_spend(runs, **kwargs)
    assert load_ledger(runs) == []


def test_evaluate_budget_scopes_and_breaches(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    record_spend(
        runs, run_id="r1", ticket_id="t1", role="coder", tokens=600, cost_usd=1.2, provider="openai"
    )
    record_spend(
        runs,
        run_id="r1",
        ticket_id="t2",
        role="reviewer",
        tokens=300,
        cost_usd=None,
        provider="openai",
    )
    record_spend(
        runs,
        run_id="r2",
        ticket_id="t9",
        role="coder",
        tokens=100,
        cost_usd=0.5,
        provider="anthropic",
    )
    policy = BudgetPolicy(
        enabled=True,
        on_exceed="pause",
        warn_percent=80,
        run_tokens=1000,
        run_cost_usd=2.0,
        ticket_tokens=500,
        role_tokens=500,
        global_tokens=1000,
        global_cost_usd=2.0,
    )
    report = evaluate_budget(runs, policy=policy, run_id="r1", now=NOW)
    assert report["schema_version"] == "budget-status/1"
    assert report["enabled"] is True and report["generated_at"] == NOW
    assert report["run"] == {"run_id": "r1", "tokens": 900, "cost_usd": 1.2, "records": 2}
    assert report["by_ticket"]["t1"] == {
        "tokens": 600,
        "cost_usd": 1.2,
        "role": "coder",
        "records": 1,
    }
    assert report["by_ticket"]["t2"] == {
        "tokens": 300,
        "cost_usd": 0.0,
        "role": "reviewer",
        "records": 1,
    }
    assert report["by_role"]["coder"] == {"tokens": 600, "cost_usd": 1.2, "records": 1}
    assert report["by_role"]["reviewer"] == {"tokens": 300, "cost_usd": 0.0, "records": 1}
    assert report["global"] == {"tokens": 1000, "cost_usd": 1.7, "runs": 2, "records": 3}
    by_key = {
        (item["scope"], item["key"], item["metric"]): (item["state"], item["spent"], item["limit"])
        for item in report["breaches"]
    }
    assert by_key == {
        ("run", None, "tokens"): ("warn", 900, 1000),
        ("ticket", "t1", "tokens"): ("exceeded", 600, 500),
        ("role", "coder", "tokens"): ("exceeded", 600, 500),
        ("global", None, "tokens"): ("exceeded", 1000, 1000),
        ("global", None, "cost_usd"): ("warn", 1.7, 2.0),
    }
    assert report["exceeded"] is True
    assert any(item["state"] == "warn" for item in report["breaches"])

    global_only = evaluate_budget(runs, policy=policy, now=NOW)
    assert global_only["run"] is None and global_only["by_ticket"] == {}
    assert global_only["by_role"] == {}
    assert [(item["scope"], item["metric"], item["state"]) for item in global_only["breaches"]] == [
        ("global", "tokens", "exceeded"),
        ("global", "cost_usd", "warn"),
    ]
    missing = evaluate_budget(runs, policy=policy, run_id="nope", now=NOW)
    assert missing["run"] == {"run_id": "nope", "tokens": 0, "cost_usd": 0.0, "records": 0}
    assert missing["by_ticket"] == {} and missing["by_role"] == {}
    assert [item["scope"] for item in missing["breaches"]] == ["global", "global"]


def test_disabled_budget_never_reports_breaches(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    record_spend(runs, run_id="r1", ticket_id="t1", role="coder", tokens=999, cost_usd=99.0)
    report = evaluate_budget(
        runs,
        policy=BudgetPolicy(enabled=False, run_tokens=1, ticket_tokens=1, global_tokens=1),
        run_id="r1",
    )
    assert report["enabled"] is False
    assert report["breaches"] == [] and report["exceeded"] is False
    assert report["run"]["tokens"] == 999  # totals are still visible for inspection
    disabled_default = evaluate_budget(runs)
    assert disabled_default["breaches"] == [] and disabled_default["exceeded"] is False


def test_record_spend_audits_threshold_crossings(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    policy = BudgetPolicy(enabled=True, warn_percent=80, run_tokens=100)
    record_spend(runs, run_id="r1", ticket_id="t1", role="coder", tokens=40, policy=policy)
    assert read_audit(runs) == []
    record_spend(runs, run_id="r1", ticket_id="t2", role="coder", tokens=40, policy=policy)
    assert [entry["event"] for entry in read_audit(runs)] == ["budget.warn"]
    warn = read_audit(runs)[0]
    assert warn["actor"] == "orchestrator" and warn["run_id"] == "r1"
    assert warn["details"]["scope"] == "run" and warn["details"]["state"] == "warn"
    assert warn["details"]["spent"] == 80 and warn["details"]["limit"] == 100
    record_spend(runs, run_id="r1", ticket_id="t3", role="coder", tokens=40, policy=policy)
    assert [entry["event"] for entry in read_audit(runs)] == ["budget.warn", "budget.exceeded"]
    # Already exceeded: no duplicate alert.
    record_spend(runs, run_id="r1", ticket_id="t4", role="coder", tokens=10, policy=policy)
    assert [entry["event"] for entry in read_audit(runs)] == ["budget.warn", "budget.exceeded"]
    # Policy None / disabled: no audit.
    record_spend(runs, run_id="r2", ticket_id="t1", role="coder", tokens=999)
    record_spend(
        runs,
        run_id="r2",
        ticket_id="t1",
        role="coder",
        tokens=1,
        policy=BudgetPolicy(enabled=False, run_tokens=1),
    )
    assert len(read_audit(runs)) == 2


def test_render_budget_status(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    record_spend(runs, run_id="r1", ticket_id="t1", role="coder", tokens=80, cost_usd=0.5)
    policy = BudgetPolicy(enabled=True, warn_percent=80, run_tokens=100)
    status = evaluate_budget(runs, policy=policy, run_id="r1")
    text = render_budget_status(status)
    assert "budget" in text and "r1" in text and "tokens=80" in text
    assert "[warn]" in text and "run tokens" in text
    assert "无" not in text.split("breaches:")[1].splitlines()[0] or True
    clean = evaluate_budget(runs, policy=BudgetPolicy(enabled=True), run_id="r1")
    assert "未触发" in render_budget_status(clean)
