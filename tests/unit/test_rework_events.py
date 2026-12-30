"""Unit: #14d rework event wiring (retry_scheduled / quarantine_created / exit_code).

The harness writes its attempt number into the worktree and exits 1; a second
attempt that still sees ``leak.txt`` exits 99. So ``[1, 1, 1]`` proves every
attempt ran on a worktree freshly re-cut from ``main`` (D-052), not a reused one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

import se
from se.config import load_config

pytestmark = pytest.mark.unit

FAIL_HARNESS = """
import json, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
attempt = request["ticket"]["attempt_no"]
if Path("leak.txt").exists():
    raise SystemExit(99)
Path("leak.txt").write_text(str(attempt), encoding="utf-8")
raise SystemExit(1)
"""


def _script(work: Path) -> Path:
    path = work / "rework_harness.py"
    path.write_text(FAIL_HARNESS, encoding="utf-8")
    return path


def _config(work: Path, script: Path):
    work.mkdir(parents=True, exist_ok=True)
    path = work / "se.toml"
    path.write_text(
        "\n".join(
            [
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return load_config(path)


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_failure_run_wires_rework_events_in_order(tmp_path: Path) -> None:
    script = _script(tmp_path)
    config = _config(tmp_path / "cfg", script)

    run_dir = se.run("rework events", config=config, runs_dir=tmp_path / "runs")
    events = _events(run_dir)

    retries = [event for event in events if event["event"] == "retry_scheduled"]
    # Two failures with budget left: attempts 1 and 2 schedule attempts 2 and 3.
    assert len(retries) == 2, [event.get("attempt") for event in retries]
    assert [event["task_id"] for event in retries] == ["T1.1", "T1.1"]
    assert [event["attempt"] for event in retries] == [2, 3]
    # The limit actually in force comes from task.md's ``retry-limit: 3``.
    assert [event["retry_limit"] for event in retries] == [3, 3]
    assert [event["reason"] for event in retries] == ["executor exit 1", "executor exit 1"]

    quarantines = [event for event in events if event["event"] == "quarantine_created"]
    assert len(quarantines) == 1
    quarantine = quarantines[0]
    assert quarantine["task_id"] == "T1.1"
    # The attempt that exhausted the budget, not the next one.
    assert quarantine["attempt"] == 3
    assert quarantine["quarantine_path"] == "quarantine/T1.1"
    assert quarantine["outcome"] == "FAIL_CONTRACT"

    finished = [
        event
        for event in events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    # T04: earlier failed attempts stay FAILED; the exhausted ticket awaiting
    # quarantine/adjudication must match its final state.tickets[].status.
    assert [event["status"] for event in finished] == ["FAILED", "FAILED", "NEEDS_HUMAN"]
    # 99 would mean an attempt saw the previous attempt's worktree.
    assert [event["exit_code"] for event in finished] == [1, 1, 1]

    retry_indexes = [
        index for index, event in enumerate(events) if event["event"] == "retry_scheduled"
    ]
    quarantine_index = next(
        index for index, event in enumerate(events) if event["event"] == "quarantine_created"
    )
    assert retry_indexes[0] < retry_indexes[1] < quarantine_index

    seqs = [event["seq"] for event in events]
    assert seqs == sorted(seqs)

    status_events = [event for event in events if event["event"] == "run_status_changed"]
    assert status_events, "events.jsonl 缺 run_status_changed"
    last = status_events[-1]
    assert last["from"] == "running"
    assert last["to"] == "needs_human"
    assert last["needs_human_count"] == 1
    assert last["reason"]

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "needs_human"
