"""Unit: #34 rerun-ticket command parsing, semantic rejections and requeue.

Only package-root public entries are imported; control commands and state are
observed through the run-directory file contract.
"""

from __future__ import annotations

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

TICKET: dict[str, Any] = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "doc",
    "role": "pm",
    "executor": "direct",
}

SUCCESS = {
    "returncode": 0,
    "pid": None,
    "result": {
        "files_modified": [],
        "evidence": [{"type": "log", "ref": "doc", "summary": "ok"}],
        "payload": {},
        "self_report": "rerun unit",
    },
}


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _place(control: Path, name: str, payload: Mapping[str, Any]) -> None:
    temp = control / f".{name}.tmp"
    temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, control / name)


class _SuccessExecutor:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return dict(SUCCESS)


class _FailingExecutor:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return {"returncode": 1, "pid": None, "result": None}


class _SelfRerunExecutor(_SuccessExecutor):
    """Publishes a rerun-ticket for its own task while the ticket is RUNNING."""

    def __init__(self) -> None:
        self.placed = False

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if not self.placed:
            _place(
                run_dir / "control",
                "000001-running.json",
                {"type": "rerun-ticket", "task_id": ticket["task_id"]},
            )
            self.placed = True
        return super().run(ticket, run_dir, on_start=on_start)


def _orchestrator(tmp_path: Path, executor: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=executor,
        probe=lambda ticket, run_dir: 0,
    )


def _assert_rejected(
    run_dir: Path, name: str, payload: Mapping[str, Any], code: str
) -> dict[str, Any]:
    control = run_dir / "control"
    rejected = control / "rejected"
    original = rejected / name
    assert original.is_file() and not (control / name).exists()
    assert _json(original) == payload
    reason = _json(rejected / f"{name[:-5]}.reason.json")
    assert reason["code"] == code
    assert isinstance(reason["message"], str) and reason["message"].strip()
    assert isinstance(reason["at"], str) and reason["at"].strip()
    assert not (control / "done" / name).exists()
    return reason


def test_rerun_ticket_parse_and_unknown_task_are_rejected(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path, _SuccessExecutor())
    run_dir = orchestrator.start("rerun parse")
    control = run_dir / "control"
    cases = {
        "00000000-0000-4000-8434-000000000001.json": {"type": "rerun-ticket"},
        "00000000-0000-4000-8434-000000000002.json": {
            "type": "rerun-ticket",
            "task_id": 123,
        },
        "00000000-0000-4000-8434-000000000003.json": {
            "type": "rerun-ticket",
            "task_id": "",
        },
        "00000000-0000-4000-8434-000000000004.json": {
            "type": "rerun-ticket",
            "task_id": "T9.9",
        },
        "00000000-0000-4000-8434-000000000005.json": {
            "type": "rerun-ticket",
            "task_id": "T1.1-a1-N_code",
        },
    }
    for name, payload in cases.items():
        _place(control, name, payload)

    assert orchestrator.run_once() is None

    for name, payload in cases.items():
        _assert_rejected(run_dir, name, payload, "INVALID_COMMAND")
    assert _json(run_dir / "state.json")["status"] == "running"
    assert not list(control.glob("*.json"))


def test_rerun_ticket_rejects_running_then_done_task(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path, _SelfRerunExecutor())
    run_dir = orchestrator.start("rerun done", tickets=[dict(TICKET)])
    control = run_dir / "control"

    result = orchestrator.run_once()

    assert result is not None and result["outcome"] == "PASS"
    running = {"type": "rerun-ticket", "task_id": "T1.1"}
    _assert_rejected(run_dir, "000001-running.json", running, "TASK_RUNNING")
    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE" and task["attempt"] == 1
    attempts_before = list(task["attempts"])
    tickets_before = list(state["tickets"])

    _place(control, "000002-done.json", {"type": "rerun-ticket", "task_id": "T1.1"})
    assert orchestrator.run_once() is None

    _assert_rejected(
        run_dir, "000002-done.json", {"type": "rerun-ticket", "task_id": "T1.1"}, "TASK_DONE"
    )
    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert task["attempts"] == attempts_before
    assert state["tickets"] == tickets_before


def test_rerun_ticket_rejects_budget_exhausted_without_spending_attempts(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path, _FailingExecutor())
    run_dir = orchestrator.start("rerun budget", tickets=[dict(TICKET)])
    control = run_dir / "control"

    assert orchestrator.run_once() is not None
    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "NEEDS_HUMAN"
    attempts_before = list(task["attempts"])
    tickets_before = list(state["tickets"])
    assert task["attempt"] >= task["retry_limit"]
    assert len(attempts_before) == 1

    payload = {"type": "rerun-ticket", "task_id": "T1.1"}
    _place(control, "000001-budget.json", payload)
    assert orchestrator.run_once() is None

    reason = _assert_rejected(run_dir, "000001-budget.json", payload, "BUDGET_EXHAUSTED")
    text = reason["message"].lower()
    assert any(word in text for word in ("budget", "exhaust", "adjudicate", "retry"))
    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempts"] == attempts_before
    assert state["tickets"] == tickets_before
    assert not (control / "done" / "000001-budget.json").exists()


def test_rerun_ticket_requeues_while_paused_and_dispatches_after_resume(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path, _SuccessExecutor())
    run_dir = orchestrator.start("rerun pause", tickets=[dict(TICKET)])
    control = run_dir / "control"
    _place(control, "000001-pause.json", {"type": "pause", "kill_running": False})
    payload = {"type": "rerun-ticket", "task_id": "T1.1", "attempt": 99, "extra": "ignored"}
    _place(control, "000002-rerun.json", payload)

    assert orchestrator.run_once() is None

    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert state["status"] == "paused"
    assert task["status"] == "READY"
    assert task["attempt"] == 0 and task["attempts"] == []
    assert (control / "done" / "000002-rerun.json").is_file()
    assert _json(control / "done" / "000002-rerun.json") == payload
    assert len(state["tickets"]) == 1
    event_text = [
        line for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert not any('"attempt": 99' in line for line in event_text if line.strip())

    _place(control, "000003-resume.json", {"type": "resume"})
    result = orchestrator.run_once()

    assert result is not None and result["outcome"] == "PASS"
    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert state["status"] == "running"
    assert task["status"] == "DONE"
    assert task["attempt"] == 1
    assert [attempt["attempt_no"] for attempt in task["attempts"]] == [1]
    tickets = [ticket for ticket in state["tickets"] if ticket["task_id"] == "T1.1"]
    assert len(tickets) == 1 and tickets[0]["attempt_no"] == 1
    assert (control / "done" / "000003-resume.json").is_file()


def _git(project: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(project),
            "-c",
            "user.name=se",
            "-c",
            "user.email=se@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class _MergeConflictThenPassCoder:
    """Attempt 1 advances ``main`` to force MERGE_CONFLICT; attempt 2 passes."""

    def __init__(self) -> None:
        self.calls = 0
        self.attempt_nos: list[int] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del on_start
        self.calls += 1
        self.attempt_nos.append(int(ticket["attempt_no"]))
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text(
            f"print('rerun attempt {ticket['attempt_no']}')\n", encoding="utf-8"
        )
        if self.calls == 1:
            project = run_dir / "project"
            (project / "src").mkdir(parents=True, exist_ok=True)
            (project / "src" / "app.py").write_text("main-version\n", encoding="utf-8")
            _git(project, "add", "src/app.py")
            _git(project, "commit", "--no-verify", "-m", "advance main")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "rerun conflict coder",
            },
        }


def _wait_file_state(run_dir: Path, predicate: Callable[[dict[str, Any]], Any]) -> Any:
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        try:
            state = _json(run_dir / "state.json")
        except (OSError, ValueError):
            state = None
        if isinstance(state, dict):
            value = predicate(state)
            if value:
                return value
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for state in {run_dir}")


def test_needs_human_rerun_resumes_resident_dispatch(tmp_path: Path) -> None:
    coder = _MergeConflictThenPassCoder()
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=coder,
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    outcome: dict[str, Any] = {}

    def _drive() -> None:
        try:
            outcome["run_dir"] = orchestrator.run_to_completion(
                "rerun needs human", wait_for_control=True
            )
        except BaseException as exc:  # pragma: no cover - surfaced in the assertion
            outcome["error"] = exc

    worker = threading.Thread(target=_drive, daemon=True)
    worker.start()
    run_dir: Path | None = None
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline and run_dir is None:
            runs = tmp_path / "runs"
            if runs.is_dir():
                dirs = sorted(item for item in runs.iterdir() if (item / "state.json").is_file())
                if dirs:
                    run_dir = dirs[0]
                    break
            time.sleep(0.02)
        assert run_dir is not None

        task_state = _wait_file_state(
            run_dir,
            lambda state: (
                state
                if state.get("status") == "needs_human"
                and next((item for item in state["tasks"] if item.get("id") == "T1.1"), {}).get(
                    "status"
                )
                == "NEEDS_HUMAN"
                and next((item for item in state["tasks"] if item.get("id") == "T1.1"), {}).get(
                    "attempt"
                )
                == 1
                else None
            ),
        )
        task = next(item for item in task_state["tasks"] if item["id"] == "T1.1")
        assert [attempt["outcome"] for attempt in task["attempts"]] == ["MERGE_CONFLICT"]
        assert "error" not in outcome, outcome.get("error")

        payload = {"type": "rerun-ticket", "task_id": "T1.1"}
        _place(run_dir / "control", "000001-rerun.json", payload)
        worker.join(timeout=45)
        assert not worker.is_alive(), "resident run did not finish after rerun-ticket"
        assert "error" not in outcome, outcome.get("error")

        state = _json(run_dir / "state.json")
        final_task = next(item for item in state["tasks"] if item["id"] == "T1.1")
        assert state["status"] == "completed"
        assert final_task["status"] == "DONE"
        assert final_task["attempt"] == 2
        assert [attempt["attempt_no"] for attempt in final_task["attempts"]] == [1, 2]
        assert [attempt["outcome"] for attempt in final_task["attempts"]] == [
            "MERGE_CONFLICT",
            "PASS",
        ]
        assert coder.attempt_nos == [1, 2]
        assert _json(run_dir / "manifest.json")["sealed_at"]
        assert (run_dir / "control" / "done" / "000001-rerun.json").is_file()
        events = [
            json.loads(line)
            for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        status_changes = [event for event in events if event["event"] == "run_status_changed"]
        resumed = [
            event
            for event in status_changes
            if event.get("from") == "needs_human" and event.get("to") == "running"
        ]
        assert len(resumed) == 1
        assert "rerun-ticket" in str(resumed[0].get("reason"))
        assert resumed[0].get("needs_human_count") == 0
    finally:
        worker.join(timeout=1)
