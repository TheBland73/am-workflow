"""End-to-end offline tests for `se schedule` CLI (Issue #142 / D-107)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(SRC), env.get("PYTHONPATH")) if p)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "se", "schedule", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _payload(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert proc.stdout.strip(), f"CLI 没有输出 JSON：stderr={proc.stderr}"
    return json.loads(proc.stdout)


def _run_of(status: dict[str, Any], run_id: str) -> dict[str, Any]:
    for run in status["runs"]:
        if run["run_id"] == run_id:
            return run
    raise AssertionError(f"run {run_id!r} not in status")


def test_schedule_cli_enqueue_status_pause_resume_run_queue(tmp_path: Path) -> None:
    state_dir = tmp_path / "scheduler"
    enqueue = _run_cli(
        tmp_path,
        "enqueue",
        "--run-id",
        "R1",
        "--tasks",
        "2",
        "--priority",
        "3",
        "--max-concurrency",
        "1",
        "--state-dir",
        str(state_dir),
    )
    assert enqueue.returncode == 0, enqueue.stderr
    st = _payload(enqueue)
    assert st["paused"] is False
    run = _run_of(st, "R1")
    assert [t["task_id"] for t in run["tasks"]] == ["T1", "T2"]
    assert run["status"] == "queued"
    assert (state_dir / "queue.json").is_file()

    status = _run_cli(tmp_path, "status", "--state-dir", str(state_dir))
    assert status.returncode == 0
    assert _run_of(_payload(status), "R1")["max_concurrency"] == 1

    enqueue2 = _run_cli(
        tmp_path, "enqueue", "--run-id", "R2", "--tasks", "1", "--state-dir", str(state_dir)
    )
    assert enqueue2.returncode == 0, enqueue2.stderr
    queued = _run_cli(tmp_path, "run-queue", "--state-dir", str(state_dir))
    assert queued.returncode == 0, queued.stderr
    result = _payload(queued)
    assert result["exit_code"] == 0
    assert result["status"]["task_counts"] == {"done": 3}
    assert _run_of(result["status"], "R1")["status"] == "completed"
    assert _run_of(result["status"], "R2")["status"] == "completed"

    enqueue3 = _run_cli(
        tmp_path, "enqueue", "--run-id", "R3", "--tasks", "1", "--state-dir", str(state_dir)
    )
    assert enqueue3.returncode == 0
    paused = _run_cli(tmp_path, "pause", "--state-dir", str(state_dir))
    assert paused.returncode == 0
    assert _payload(paused)["paused"] is True
    blocked = _run_cli(tmp_path, "run-queue", "--state-dir", str(state_dir))
    assert blocked.returncode == 5, blocked.stderr
    blocked_payload = _payload(blocked)
    assert blocked_payload["exit_code"] == 5
    assert _run_of(blocked_payload["status"], "R3")["tasks"][0]["status"] == "queued"

    resumed = _run_cli(tmp_path, "resume", "--state-dir", str(state_dir))
    assert resumed.returncode == 0
    assert _payload(resumed)["paused"] is False
    done = _run_cli(tmp_path, "run-queue", "--state-dir", str(state_dir))
    assert done.returncode == 0, done.stderr
    assert _run_of(_payload(done)["status"], "R3")["status"] == "completed"


def test_schedule_cli_budget_exit_codes_and_audit_events(tmp_path: Path) -> None:
    pause_dir = tmp_path / "pause"
    enqueue = _run_cli(
        tmp_path,
        "enqueue",
        "--run-id",
        "P1",
        "--tasks",
        "2",
        "--max-attempts",
        "1",
        "--on-exceed",
        "pause",
        "--state-dir",
        str(pause_dir),
    )
    assert enqueue.returncode == 0, enqueue.stderr
    paused = _run_cli(tmp_path, "run-queue", "--state-dir", str(pause_dir))
    assert paused.returncode == 3, paused.stderr
    payload = _payload(paused)
    assert payload["exit_code"] == 3
    assert payload["status"]["paused"] is True
    run = _run_of(payload["status"], "P1")
    assert run["budget_exceeded"]["resource"] == "attempts"
    assert run["budget_exceeded"]["policy"] == "pause"
    assert [t["status"] for t in run["tasks"]] == ["done", "queued"]
    events = [
        json.loads(line)
        for line in (pause_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    budget_events = [event for event in events if event["type"] == "budget_exceeded"]
    assert len(budget_events) == 1
    assert budget_events[0]["action"] == "paused"
    assert budget_events[0]["resource"] == "attempts"
    assert budget_events[0]["used"] == 2
    assert budget_events[0]["limit"] == 1

    terminate_dir = tmp_path / "terminate"
    enqueue_t = _run_cli(
        tmp_path,
        "enqueue",
        "--run-id",
        "T1",
        "--tasks",
        "2",
        "--max-attempts",
        "1",
        "--on-exceed",
        "terminate",
        "--state-dir",
        str(terminate_dir),
    )
    assert enqueue_t.returncode == 0, enqueue_t.stderr
    terminated = _run_cli(tmp_path, "run-queue", "--state-dir", str(terminate_dir))
    assert terminated.returncode == 4, terminated.stderr
    payload_t = _payload(terminated)
    assert payload_t["exit_code"] == 4
    assert payload_t["status"]["paused"] is False
    run_t = _run_of(payload_t["status"], "T1")
    assert run_t["status"] == "terminated"
    assert run_t["termination_reason"] == "budget"
    assert [t["status"] for t in run_t["tasks"]] == ["done", "terminated"]
    events_t = [
        json.loads(line)
        for line in (terminate_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    budget_events_t = [event for event in events_t if event["type"] == "budget_exceeded"]
    assert len(budget_events_t) == 1
    assert budget_events_t[0]["action"] == "terminated"
    assert budget_events_t[0]["policy"] == "terminate"


def test_schedule_cli_rejects_bad_enqueue(tmp_path: Path) -> None:
    proc = _run_cli(tmp_path, "enqueue", "--tasks", "1")
    assert proc.returncode != 0
