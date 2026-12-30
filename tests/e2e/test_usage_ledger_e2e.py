"""157c e2e: usage ledger written by a real ``se.run`` (fake CLI harness)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import se
import se.usage as usage
from se.config import load_config

pytestmark = pytest.mark.e2e

STATE_KEYS = set(
    "run_id seq status project_path graph_ref config versions "
    "tasks tickets running queue quarantine evaluation".split()
)
MANIFEST_KEYS = {
    "run_id",
    "created_at",
    "idea",
    "project_path",
    "config",
    "versions",
    "roles",
    "sealed_at",
    "evaluation",
}

_USAGE_HARNESS = """
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "usage e2e fake harness",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
print(json.dumps({
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "done",
    "usage": {
        "input_tokens": 1000,
        "output_tokens": 200,
        "cache_read_input_tokens": 300,
        "cache_creation_input_tokens": 50,
    },
    "total_cost_usd": 0.012345,
    "num_turns": 7,
    "model": "claude-opus-5-5",
}))
"""

_EXIT_HARNESS = """
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
print("I cannot do this ticket.")
raise SystemExit(1)
"""


def _toml(script: Path, *, usage_body: str = "", extra: str = "") -> str:
    lines = [
        "[harness]",
        'default = "claude"',
        f"claude_bin = {json.dumps(sys.executable)}",
        f"claude_args = [{json.dumps(str(script))}]",
        "",
    ]
    if extra:
        lines += [extra.strip(), ""]
    if usage_body:
        lines += [usage_body.strip(), ""]
    return "\n".join(lines)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_config(tmp_path: Path, script: Path, **kwargs: Any) -> Any:
    (tmp_path / "se.toml").write_text(_toml(script, **kwargs), encoding="utf-8")
    return load_config(tmp_path / "se.toml")


def _run(tmp_path: Path, script: Path, **kwargs: Any) -> Path:
    config = _write_config(tmp_path, script, **kwargs)
    return se.run("usage ledger e2e", config=config, runs_dir=tmp_path / "runs")


def test_completed_run_writes_usage_ledger_consistent_with_state(tmp_path: Path) -> None:
    script = tmp_path / "usage_harness.py"
    script.write_text(_USAGE_HARNESS, encoding="utf-8")
    run_dir = _run(tmp_path, script, usage_body="[usage]\nretention_days = 14\n")

    state = _json(run_dir / "state.json")
    manifest = _json(run_dir / "manifest.json")
    assert state["status"] == "completed"
    assert set(state) == STATE_KEYS
    assert set(manifest) == MANIFEST_KEYS
    assert manifest["sealed_at"]
    assert state["config"]["usage"] == {"enabled": True, "retention_days": 14}

    records = usage.load_usage(run_dir)
    summary = usage.load_usage_summary(run_dir)
    assert summary is not None
    tickets = state["tickets"]
    assert len(tickets) == 15
    assert len(records) == len(tickets)
    assert [record["seq"] for record in records] == list(range(1, 16))
    assert [record["ticket"] for record in records] == [ticket["id"] for ticket in tickets]
    assert all(record["run_id"] == run_dir.name for record in records)
    assert all(record["schema_version"] == "usage-record/1" for record in records)
    assert summary["run_id"] == run_dir.name
    assert summary["schema_version"] == "usage-summary/1"
    assert summary["records"] == 15
    assert summary["reported_records"] == 1
    assert summary["unavailable_records"] == 14

    by_role = {}
    for record in records:
        by_role.setdefault(record["role"], []).append(record)
    coding = next(record for record in records if record["kind"] == "coding")
    assert coding["executor"] == "cli"
    assert coding["status"] == "reported"
    assert coding["reporter"] == "claude"
    assert coding["harness"] == "claude"
    assert coding["model"] == "claude-opus-5-5"
    assert coding["tokens"] == {
        "input": 1000,
        "output": 200,
        "cache_read": 300,
        "cache_write": 50,
        "total": 1550,
    }
    assert coding["cost"] == {"usd": 0.012345, "source": "reported"}
    assert coding["requests"] == 7
    assert coding["tool_calls"] is None
    assert coding["error_code"] is None
    assert coding["attempt"] == 1
    assert coding["task_id"] == "T1.1"
    coding_ticket = next(ticket for ticket in tickets if ticket["id"] == coding["ticket"])
    assert coding["node"] == coding_ticket["node_id"]
    assert coding["attempt"] == coding_ticket["attempt_no"]
    assert coding["role"] == coding_ticket["role"]
    assert coding["duration_ms"] >= 0

    reviewer = next(record for record in records if record["role"] == "reviewer")
    assert reviewer["executor"] == "direct"
    assert reviewer["status"] == "unavailable"
    assert reviewer["reporter"] == "none"
    assert reviewer["harness"] is None
    assert reviewer["cost"] == {"usd": None, "source": "none"}
    assert reviewer["tokens"]["total"] == 0
    assert reviewer["error_code"] is None
    assert any(
        ticket["id"] == reviewer["ticket"] and ticket["role"] == "reviewer" for ticket in tickets
    )
    assert len(by_role.get("coder", [])) == 1
    assert len(by_role.get("reviewer", [])) == 1

    totals = summary["totals"]
    assert totals["tokens"] == coding["tokens"]
    assert totals["cost_usd"] == 0.012345
    assert totals["cost_known_records"] == 1
    assert totals["cost_complete"] is False  # unavailable records make cost incomplete
    assert totals["requests"] == 7
    assert totals["requests_known_records"] == 1
    assert totals["tool_calls_known_records"] == 0
    assert totals["records"] == 15
    assert totals["reported"] == 1
    assert totals["unavailable"] == 14
    assert summary["by_executor"]["cli"]["records"] == 1
    assert summary["by_executor"]["direct"]["records"] == 14
    assert summary["by_harness"]["claude"]["records"] == 1
    assert summary["by_harness"]["none"]["records"] == 14
    assert summary["by_model"]["claude-opus-5-5"]["records"] == 1
    assert summary["by_model"]["unknown"]["records"] == 14
    assert summary["degraded"] == [
        record["ticket"] for record in records if record["status"] == "unavailable"
    ]
    assert summary["by_ticket"][-1]["ticket"] == reviewer["ticket"]
    assert summary["by_ticket"][-1]["status"] == "unavailable"
    assert summary["retention"]["days"] == 14
    latest = max(
        datetime.fromisoformat(record["recorded_at"].replace("Z", "+00:00")) for record in records
    )
    expected_expiry = (
        (latest + timedelta(days=14)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    )
    assert summary["retention"]["expires_at"] == expected_expiry

    # The ledger is written before the seal and never adds an event or a state key.
    assert latest <= datetime.fromisoformat(manifest["sealed_at"].replace("Z", "+00:00"))
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    names = {event["event"] for event in events}
    event_table = {
        "run_started",
        "template_frozen",
        "task_created",
        "ticket_selected",
        "ticket_dispatched",
        "ticket_finished",
        "outcome_derived",
        "retry_scheduled",
        "quarantine_created",
        "adjudication_received",
        "human_accept",
        "merge_completed",
        "changelog_appended",
        "task_graph_sealed",
        "run_status_changed",
        "config_error",
        "startup_reconciled",
        "run_completed",
        "run_failed",
        "doc_status_changed",
        "goal_snapshot_frozen",
        "evaluation_round_started",
        "evaluation_review_completed",
        "evaluation_decision_recorded",
        "evaluation_author_revised",
        "evaluation_acceptance_recorded",
        "evaluation_human_decision_recorded",
        "evaluation_terminated",
        # Main's acceptance-contract freeze emits one of these with
        # ``task_graph_sealed``; they are existing main events, not usage events.
        "acceptance_frozen",
        "acceptance_skipped",
    }
    assert names <= event_table  # closed main event vocabulary: no usage event was added
    # The task verdicts are unchanged: the ledger never feeds state derivation.
    assert state["tasks"][-1]["id"] == "T1.1"
    assert state["tasks"][-1]["status"] == "DONE"
    assert state["tasks"][-1]["attempts"][-1]["outcome"] == "PASS"


def test_usage_enabled_false_writes_no_files_and_run_still_completes(tmp_path: Path) -> None:
    script = tmp_path / "usage_harness.py"
    script.write_text(_USAGE_HARNESS, encoding="utf-8")
    run_dir = _run(tmp_path, script, usage_body="[usage]\nenabled = false\n")

    state = _json(run_dir / "state.json")
    assert state["status"] == "completed"
    assert state["tasks"][-1]["id"] == "T1.1"
    assert state["tasks"][-1]["status"] == "DONE"
    assert len(state["tickets"]) == 15
    assert not (run_dir / "usage.jsonl").exists()
    assert not (run_dir / "usage.json").exists()
    assert usage.load_usage(run_dir) == []
    assert usage.load_usage_summary(run_dir) is None
    manifest = _json(run_dir / "manifest.json")
    assert manifest["sealed_at"]
    assert state["config"]["usage"]["enabled"] is False


def test_ledger_write_failure_never_changes_verdicts_or_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "usage_harness.py"
    script.write_text(_USAGE_HARNESS, encoding="utf-8")
    calls: list[dict[str, Any]] = []

    def _boom(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        raise RuntimeError("usage ledger explode")

    monkeypatch.setattr(usage, "record_usage", _boom)
    run_dir = _run(tmp_path, script)

    state = _json(run_dir / "state.json")
    manifest = _json(run_dir / "manifest.json")
    assert state["status"] == "completed"
    assert manifest["sealed_at"]
    assert len(calls) == 15
    assert len(state["tickets"]) == 15
    assert all(ticket["status"] == "DONE" for ticket in state["tickets"])
    assert state["tasks"][-1]["status"] == "DONE"
    assert [attempt["outcome"] for attempt in state["tasks"][-1]["attempts"]] == ["PASS"]
    assert not (run_dir / "usage.jsonl").exists()
    assert not (run_dir / "usage.json").exists()


def test_failed_coding_records_exit_nonzero_without_touching_verdicts(tmp_path: Path) -> None:
    script = tmp_path / "exit_harness.py"
    script.write_text(_EXIT_HARNESS, encoding="utf-8")
    run_dir = _run(tmp_path, script, extra="[run]\nattempt_limit = 1\n")

    state = _json(run_dir / "state.json")
    assert state["status"] != "completed"
    coding_task = state["tasks"][-1]
    assert coding_task["id"] == "T1.1"
    assert coding_task["status"] == "NEEDS_HUMAN"
    assert [attempt["outcome"] for attempt in coding_task["attempts"]] == ["FAIL_CONTRACT"] * 3
    records = usage.load_usage(run_dir)
    coding = next(record for record in records if record["kind"] == "coding")
    assert coding["status"] == "unavailable"
    assert coding["error_code"] == "exit_nonzero"
    assert coding["reporter"] == "none"
    assert len(records) == len(state["tickets"]) == 16
    failing = [record for record in records if record["error_code"] == "exit_nonzero"]
    assert [record["ticket"] for record in failing] == [
        "T1.1-a1-N_code",
        "T1.1-a2-N_fix",
        "T1.1-a3-N_fix",
    ]
    summary = usage.load_usage_summary(run_dir)
    assert summary is not None
    assert summary["unavailable_records"] == len(records)
    assert coding["ticket"] in summary["degraded"]
    assert summary["totals"]["tokens"]["total"] == 0
    assert summary["totals"]["cost_usd"] is None
    assert summary["totals"]["cost_complete"] is False
