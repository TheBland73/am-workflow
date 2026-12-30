"""Unit: #35a coding-ticket adjudication (validation, accept, retry).

Only package-root public entries are imported; control commands, state,
events and changelog are observed through the run-directory contracts.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _place(control: Path, name: str, payload: str | Mapping[str, Any]) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _changelog(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _git(project: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(project), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.strip()


class _FailingCoder:
    """Write an allowed file, fail contract for attempts before ``succeed_from``."""

    def __init__(self, *, succeed_from: int | None = None) -> None:
        self._succeed_from = succeed_from

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text(
            f"VALUE = {ticket['attempt_no']!r}\n", encoding="utf-8"
        )
        if self._succeed_from is not None and int(ticket["attempt_no"]) >= self._succeed_from:
            return {
                "returncode": 0,
                "pid": None,
                "result": {
                    "files_modified": [{"path": "src/app.py", "change": "created"}],
                    "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                    "payload": {},
                    "self_report": "unit adjudicate",
                },
            }
        return {"returncode": 1, "pid": None, "result": None}


class _NoChangeFailingCoder:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return {"returncode": 1, "pid": None, "result": None}


class _NoopExecutor:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return {}


def _orchestrator(tmp_path: Path, executor: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=executor,
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )


def _wait_state(
    run_dir: Path, predicate: Callable[[dict[str, Any]], Any], timeout: float = 30
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            state = _json(run_dir / "state.json")
        except (OSError, ValueError):
            state = None
        if isinstance(state, dict) and predicate(state):
            return state
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for state in {run_dir}")


def _start_resident(tmp_path: Path, executor: Any) -> tuple[threading.Thread, Path, dict[str, Any]]:
    orchestrator = _orchestrator(tmp_path, executor)
    outcome: dict[str, Any] = {}

    def drive() -> None:
        try:
            outcome["run_dir"] = orchestrator.run_to_completion(
                "adjudicate unit", wait_for_control=True
            )
        except BaseException as exc:  # pragma: no cover - surfaced in the test
            outcome["error"] = exc

    worker = threading.Thread(target=drive, daemon=True)
    worker.start()
    run_dir: Path | None = None
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline and run_dir is None:
        runs = tmp_path / "runs"
        if runs.is_dir():
            dirs = sorted(item for item in runs.iterdir() if (item / "state.json").is_file())
            if dirs:
                run_dir = dirs[0]
        time.sleep(0.02)
    assert run_dir is not None, "resident run directory was not created"
    return worker, run_dir, outcome


def _task(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    return next((item for item in state.get("tasks") or [] if item.get("id") == task_id), {})


def _wait_exhausted(run_dir: Path, task_id: str = "T1.1") -> dict[str, Any]:
    def ready(state: dict[str, Any]) -> bool:
        task = _task(state, task_id)
        return (
            state.get("status") == "needs_human"
            and task.get("status") == "NEEDS_HUMAN"
            and len(task.get("attempts") or []) == 3
            and (run_dir / "quarantine" / task_id).is_dir()
        )

    return _wait_state(run_dir, ready)


def test_adjudicate_validation_and_semantic_rejections(tmp_path: Path) -> None:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_NoopExecutor(),
        probe=lambda ticket, run_dir: 0,
    )
    ticket = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }
    run_dir = orchestrator.start("adjudicate parse", tickets=[ticket])
    control = run_dir / "control"
    cases: list[tuple[str, str | dict[str, Any], str]] = [
        ("0001-bad.json", "{not-json", "INVALID_COMMAND"),
        (
            "0002-missing.json",
            {"type": "adjudicate", "decision": "accept", "reason": "x"},
            "INVALID_COMMAND",
        ),
        (
            "0003-decision.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": "maybe", "reason": "x"},
            "INVALID_COMMAND",
        ),
        (
            "0003b-list.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": ["accept"], "reason": "x"},
            "INVALID_COMMAND",
        ),
        (
            "0003c-dict.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": {"a": 1}, "reason": "x"},
            "INVALID_COMMAND",
        ),
        (
            "0004-reason.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": "accept", "reason": "  "},
            "INVALID_COMMAND",
        ),
        (
            "0005-not-needs.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": "accept", "reason": "wait"},
            "NOT_NEEDS_HUMAN",
        ),
        (
            "0006-unknown-task.json",
            {"type": "adjudicate", "task_id": "T9.9", "decision": "reject", "reason": "x"},
            "INVALID_COMMAND",
        ),
        ("9999-pause.json", {"type": "pause", "kill_running": False}, ""),
    ]
    for name, payload, _code in cases:
        _place(control, name, payload)

    assert orchestrator.run_once() is None

    rejected = control / "rejected"
    for name, _payload, code in cases:
        if not code:
            assert (control / "done" / name).is_file()
            continue
        assert (rejected / name).is_file() and not (control / name).exists()
        reason = _json(rejected / f"{name[:-5]}.reason.json")
        assert reason["code"] == code
        assert isinstance(reason["message"], str) and reason["message"].strip()
        assert isinstance(reason["at"], str) and reason["at"].strip()
        assert not (control / "done" / name).exists()
    assert _json(run_dir / "state.json")["status"] == "paused"
    assert not any(event["event"] == "adjudication_received" for event in _events(run_dir))


def test_accept_merges_quarantine_and_seals_resident_run(tmp_path: Path) -> None:
    worker, run_dir, outcome = _start_resident(tmp_path, _FailingCoder())
    try:
        exhausted = _wait_exhausted(run_dir)
        task = _task(exhausted, "T1.1")
        assert task["attempt"] == 3 and task["quarantine"] == "quarantine/T1.1"
        assert (run_dir / "quarantine" / "T1.1" / "src" / "app.py").is_file()

        payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": "human accept unit",
        }
        _place(run_dir / "control", "0001-accept.json", payload)
        worker.join(timeout=45)
        assert not worker.is_alive(), "resident run did not finish after accept"
        assert "error" not in outcome, outcome.get("error")

        state = _json(run_dir / "state.json")
        final_task = _task(state, "T1.1")
        assert state["status"] == "completed"
        assert final_task["status"] == "DONE" and final_task["human_accept"] is True
        assert (run_dir / "quarantine" / "T1.1").is_dir()
        assert _json(run_dir / "manifest.json")["sealed_at"]
        assert (run_dir / "control" / "done" / "0001-accept.json").is_file()

        events = _events(run_dir)
        received = next(event for event in events if event["event"] == "adjudication_received")
        human = next(event for event in events if event["event"] == "human_accept")
        merge = next(event for event in events if event["event"] == "merge_completed")
        assert received["decision"] == "accept" and received["command_file"] == "0001-accept.json"
        assert human["merged"] is True and human["reason"] == "human accept unit"
        assert human["commit"] == merge["commit"] and merge["human_accept"] is True
        assert any(item["path"] == "src/app.py" for item in merge["files_modified"])
        entries = _changelog(run_dir)
        assert [entry["status"] for entry in entries] == ["HUMAN_ACCEPT"]
        assert entries[0]["human_accept"] is True and entries[0]["commit"] == merge["commit"]

        parents = _git(run_dir / "project", "rev-list", "--parents", "-n", "1", merge["commit"])
        assert len(parents.split()) >= 3, "accept merge must be a --no-ff merge commit"
        assert "3" in _git(run_dir / "project", "show", f"{merge['commit']}:src/app.py")
    finally:
        worker.join(timeout=1)


def test_retry_resets_budget_keeps_history_and_injects_reason(tmp_path: Path) -> None:
    worker, run_dir, outcome = _start_resident(tmp_path, _FailingCoder(succeed_from=4))
    try:
        exhausted = _wait_exhausted(run_dir)
        task = _task(exhausted, "T1.1")
        old_attempts = copy.deepcopy(task["attempts"])
        old_ids = {ticket["id"] for ticket in exhausted["tickets"] if ticket["task_id"] == "T1.1"}
        assert [item["attempt_no"] for item in old_attempts] == [1, 2, 3]

        reason = "unit retry reason"
        payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "retry",
            "reason": reason,
        }
        _place(run_dir / "control", "0001-retry.json", payload)
        worker.join(timeout=45)
        assert not worker.is_alive(), "resident run did not finish after retry"
        assert "error" not in outcome, outcome.get("error")

        state = _json(run_dir / "state.json")
        final_task = _task(state, "T1.1")
        assert state["status"] == "completed"
        assert final_task["status"] == "DONE"
        assert final_task["attempt"] == 1
        attempts = final_task["attempts"]
        assert [item["attempt_no"] for item in attempts] == [1, 2, 3, 4]
        assert [item["outcome"] for item in attempts] == ["FAIL_CONTRACT"] * 3 + ["PASS"]
        assert attempts[:3] == old_attempts
        assert not (run_dir / "quarantine" / "T1.1").exists()
        assert not any(entry.get("task_id") == "T1.1" for entry in state.get("quarantine") or [])
        tickets = [
            ticket
            for ticket in state["tickets"]
            if ticket["task_id"] == "T1.1" and ticket.get("executor") == "cli"
        ]
        assert sorted(ticket["attempt_no"] for ticket in tickets) == [1, 2, 3, 4]
        assert old_ids.issubset({ticket["id"] for ticket in tickets})
        assert all(ticket["status"] != "NEEDS_HUMAN" for ticket in tickets)
        assert all(ticket["status"] == "FAILED" for ticket in tickets if ticket["attempt_no"] <= 3)
        new_ticket = next(ticket for ticket in tickets if ticket["attempt_no"] == 4)
        assert reason in json.dumps(new_ticket.get("prior_evidence"), ensure_ascii=False)
        assert reason in json.dumps(attempts[3].get("prior_evidence"), ensure_ascii=False)

        events = _events(run_dir)
        received = next(event for event in events if event["event"] == "adjudication_received")
        assert received["decision"] == "retry" and received["reason"] == reason
        assert not any(event["event"] == "human_accept" for event in events)
        assert [entry["status"] for entry in _changelog(run_dir)] == ["SUCCESS"]
        assert _json(run_dir / "manifest.json")["sealed_at"]
    finally:
        worker.join(timeout=1)


def test_accept_empty_quarantine_is_rejected_merge_failed(tmp_path: Path) -> None:
    worker, run_dir, outcome = _start_resident(tmp_path, _NoChangeFailingCoder())
    try:
        _wait_exhausted(run_dir)
        control = run_dir / "control"
        name = "0001-accept.json"
        payload = {"type": "adjudicate", "task_id": "T1.1", "decision": "accept", "reason": "x"}
        _place(control, name, payload)
        rejected = control / "rejected"
        reason_path = rejected / f"{name[:-5]}.reason.json"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if (
                (rejected / name).is_file()
                and reason_path.is_file()
                and not (control / name).exists()
            ):
                break
            time.sleep(0.02)
        assert (rejected / name).is_file() and reason_path.is_file()
        assert _json(reason_path)["code"] == "MERGE_FAILED"
        state = _json(run_dir / "state.json")
        assert state["status"] == "needs_human"
        assert _task(state, "T1.1")["status"] == "NEEDS_HUMAN"
        assert (run_dir / "quarantine" / "T1.1").is_dir()
        assert not _json(run_dir / "manifest.json")["sealed_at"]
        assert worker.is_alive() and "error" not in outcome
        assert not any(
            event["event"] in {"human_accept", "merge_completed"} for event in _events(run_dir)
        )
        assert _changelog(run_dir) == []
        _place(
            control,
            "0002-reject.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": "reject", "reason": "stop"},
        )
        worker.join(timeout=30)
        assert not worker.is_alive() and "error" not in outcome
        assert _json(run_dir / "state.json")["status"] == "failed"
        assert _json(run_dir / "manifest.json")["sealed_at"]
    finally:
        worker.join(timeout=1)
