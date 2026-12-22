"""Unit: #35b document planning retries, C validation and adjudication.

Only package-root public entries are imported; behaviour is observed through
the run directory (state, events, control channel, artifacts).
"""

from __future__ import annotations

import json
import os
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


def _place(control: Path, name: str, payload: Mapping[str, Any]) -> None:
    temp = control / f".{name}.tmp"
    temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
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


def _task(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    return next((item for item in state.get("tasks") or [] if item.get("id") == task_id), {})


def _tickets(state: Mapping[str, Any], task_id: str) -> list[dict[str, Any]]:
    return [item for item in state.get("tickets") or [] if item.get("task_id") == task_id]


def _strip_frontmatter_fields(document: str, fields: tuple[str, ...]) -> str:
    lines = [
        line
        for line in document.splitlines()
        if not line.startswith(tuple(f + ":" for f in fields))
    ]
    return "\n".join(lines)


class _InvalidDesignPlanner(PlanningExecutor):
    """Render an invalid ``design.md`` on every attempt."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] != "P-DESIGN":
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        payload["document"] = _strip_frontmatter_fields(
            payload["document"], ("author_role", "version")
        )
        result["payload"] = payload
        return dict(outcome, result=result)


class _InvalidTaskPlanner(PlanningExecutor):
    """Render ``task.md`` with a dangling design anchor until repaired on disk."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] != "P-TASK":
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        payload["document"] = payload["document"].replace(
            "design-section: 1;", "design-section: 9;"
        )
        result["payload"] = payload
        return dict(outcome, result=result)


class _RejectDuringTestPlanner(_InvalidDesignPlanner):
    """Exhaust ``P-DESIGN``, then submit ``reject`` while ``P-TEST`` is RUNNING."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket["task_id"] == "P-TEST":
            control = run_dir / "control"
            control.mkdir(parents=True, exist_ok=True)
            temp = control / ".reject.tmp"
            temp.write_text(
                json.dumps(
                    {
                        "type": "adjudicate",
                        "task_id": "P-DESIGN",
                        "decision": "reject",
                        "reason": "reject design while test runs",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.replace(temp, control / "00000000-0000-4000-843b-000000000999.json")
        return super().run(ticket, run_dir, on_start=on_start)


class _FlakyDiscussionPlanner(PlanningExecutor):
    """Fail the first three ``discussion.md`` attempts, then pass on attempt 4."""

    def __init__(self) -> None:
        self.calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] != "P-DISCUSSION" or ticket.get("kind") != "discussion":
            return outcome
        self.calls += 1
        if self.calls > 3:
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        payload["claim"] = ""
        result["payload"] = payload
        return dict(outcome, result=result)


def _orchestrator(tmp_path: Path, planner: PlanningExecutor) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )


def _start_resident(
    tmp_path: Path, planner: PlanningExecutor
) -> tuple[threading.Thread, Path, dict[str, Any]]:
    orchestrator = _orchestrator(tmp_path, planner)
    outcome: dict[str, Any] = {}

    def drive() -> None:
        try:
            outcome["run_dir"] = orchestrator.run_to_completion(
                "doc adjudicate", wait_for_control=True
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


def test_invalid_doc_exhausts_without_quarantine_while_independent_branch_passes(
    tmp_path: Path,
) -> None:
    run_dir = _orchestrator(tmp_path, _InvalidDesignPlanner()).run_to_completion("exhaust doc")

    state = _json(run_dir / "state.json")
    assert state["status"] == "needs_human"
    design = _task(state, "P-DESIGN")
    assert design["status"] == "NEEDS_HUMAN" and design["attempt"] == 3
    assert [item["attempt_no"] for item in design["attempts"]] == [1, 2, 3]
    assert [item["outcome"] for item in design["attempts"]] == ["FAIL_CONTRACT"] * 3
    design_tickets = _tickets(state, "P-DESIGN")
    assert [ticket["status"] for ticket in design_tickets] == ["FAILED", "FAILED", "NEEDS_HUMAN"]
    assert _task(state, "P-TEST")["status"] == "DONE"
    assert _tickets(state, "P-TASK") == []
    assert "quarantine" not in design and not (run_dir / "quarantine" / "P-DESIGN").exists()
    assert _json(run_dir / "manifest.json")["sealed_at"] is None

    events = _events(run_dir)
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert [(event["task_id"], event["attempt"], event["retry_limit"]) for event in retries] == [
        ("P-DESIGN", 2, 3),
        ("P-DESIGN", 3, 3),
    ]
    assert not any(event["event"] == "quarantine_created" for event in events)


def test_doc_accept_rejects_failed_c_validation_then_accepts_without_changelog(
    tmp_path: Path,
) -> None:
    worker, run_dir, outcome = _start_resident(tmp_path, _InvalidTaskPlanner())
    control = run_dir / "control"
    name = "00000000-0000-4000-843b-000000000901.json"
    try:
        _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "needs_human"
                and _task(state, "P-TASK").get("status") == "NEEDS_HUMAN"
                and len(_task(state, "P-TASK").get("attempts") or []) == 3
            ),
        )
        before = (run_dir / "state.json").read_text(encoding="utf-8")
        events_before = len(_events(run_dir))

        bad = {
            "type": "adjudicate",
            "task_id": "P-TASK",
            "decision": "accept",
            "reason": "accept invalid task doc",
        }
        _place(control, name, bad)
        rejected = control / "rejected"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (rejected / name).is_file():
            time.sleep(0.02)
        assert (rejected / name).is_file()
        reason = _json(rejected / f"{name[:-5]}.reason.json")
        assert reason["code"] == "DOC_VALIDATION_FAILED" and reason["message"].strip()
        assert (run_dir / "state.json").read_text(encoding="utf-8") == before
        assert len(_events(run_dir)) == events_before
        assert _changelog(run_dir) == []
        assert worker.is_alive()

        task_md = run_dir / "artifacts" / "task.md"
        task_md.write_text(
            task_md.read_text(encoding="utf-8").replace("design-section: 9;", "design-section: 1;"),
            encoding="utf-8",
        )
        good = {
            "type": "adjudicate",
            "task_id": "P-TASK",
            "decision": "accept",
            "reason": "accept repaired task doc",
        }
        _place(control, name, good)
        worker.join(timeout=45)
        assert not worker.is_alive() and "error" not in outcome, outcome.get("error")
        assert (control / "done" / name).is_file()

        final = _json(run_dir / "state.json")
        task = _task(final, "P-TASK")
        assert final["status"] == "completed" and task["status"] == "DONE"
        assert task.get("human_accept") is True
        assert [ticket["status"] for ticket in _tickets(final, "P-TASK")] == [
            "FAILED",
            "FAILED",
            "DONE",
        ]
        assert _json(run_dir / "manifest.json")["sealed_at"]
        events = _events(run_dir)
        human = [event for event in events if event["event"] == "human_accept"]
        assert len(human) == 1 and human[0]["merged"] is False
        assert human[0]["reason"] == good["reason"]
        assert not any(
            event["event"] in {"merge_completed", "changelog_appended"} for event in events
        )
        assert _changelog(run_dir) == []
    finally:
        worker.join(timeout=1)


def test_doc_reject_during_running_planning_ticket_seals_and_returns(tmp_path: Path) -> None:
    run_dir = _orchestrator(tmp_path, _RejectDuringTestPlanner()).run_to_completion(
        "reject concurrent", wait_for_control=True
    )

    state = _json(run_dir / "state.json")
    assert state["status"] == "failed"
    assert _json(run_dir / "manifest.json")["sealed_at"]
    assert _task(state, "P-DESIGN")["status"] == "FAILED"
    assert _task(state, "P-TEST")["status"] == "FAILED"
    assert _task(state, "P-TASK")["status"] == "BLOCKED"
    assert all(item.get("status") != "RUNNING" for item in state["tasks"])
    assert all(item.get("status") != "RUNNING" for item in state["tickets"])
    assert [ticket["status"] for ticket in _tickets(state, "P-DESIGN")] == [
        "FAILED",
        "FAILED",
        "FAILED",
    ]
    test_tickets = _tickets(state, "P-TEST")
    assert len(test_tickets) == 1 and test_tickets[0]["status"] == "FAILED"
    events = _events(run_dir)
    assert events[-1]["event"] == "run_failed"
    assert events[-1]["phase"] == "human_reject" and events[-1]["task_id"] == "P-DESIGN"
    assert int(state["seq"]) <= int(events[-1]["seq"])
    assert (run_dir / "control" / "done" / "00000000-0000-4000-843b-000000000999.json").is_file()


def test_doc_retry_resets_budget_keeps_history_and_injects_reason(tmp_path: Path) -> None:
    planner = _FlakyDiscussionPlanner()
    worker, run_dir, outcome = _start_resident(tmp_path, planner)
    control = run_dir / "control"
    name = "00000000-0000-4000-843b-000000000902.json"
    try:
        _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "needs_human"
                and _task(state, "P-DISCUSSION").get("status") == "NEEDS_HUMAN"
                and len(_task(state, "P-DISCUSSION").get("attempts") or []) == 3
            ),
        )
        reason = "human retry reason"
        payload = {
            "type": "adjudicate",
            "task_id": "P-DISCUSSION",
            "decision": "retry",
            "reason": reason,
        }
        _place(control, name, payload)
        worker.join(timeout=45)
        assert not worker.is_alive() and "error" not in outcome, outcome.get("error")

        final = _json(run_dir / "state.json")
        task = _task(final, "P-DISCUSSION")
        assert final["status"] == "completed" and task["status"] == "DONE"
        assert task["attempt"] == 1
        attempts = task["attempts"]
        assert [item["attempt_no"] for item in attempts] == [1, 2, 3, 4]
        assert [item["outcome"] for item in attempts] == [
            "FAIL_CONTRACT",
            "FAIL_CONTRACT",
            "FAIL_CONTRACT",
            "PASS",
        ]
        tickets = _tickets(final, "P-DISCUSSION")
        assert [ticket["attempt_no"] for ticket in tickets] == [1, 2, 3, 4, 4, 4]
        assert [ticket["status"] for ticket in tickets] == [
            "FAILED",
            "FAILED",
            "FAILED",
            "DONE",
            "DONE",
            "DONE",
        ]
        assert "-a4-" in tickets[-1]["id"]
        assert reason in json.dumps(attempts[-1].get("prior_evidence"), ensure_ascii=False)
        assert reason in json.dumps(tickets[-1].get("prior_evidence"), ensure_ascii=False)
        assert not (run_dir / "quarantine" / "P-DISCUSSION").exists()
        events = _events(run_dir)
        assert any(
            event["event"] == "adjudication_received"
            and event["task_id"] == "P-DISCUSSION"
            and event["decision"] == "retry"
            and event["reason"] == reason
            for event in events
        )
        assert not any(event["event"] == "human_accept" for event in events)
        assert _changelog(run_dir) == []
    finally:
        worker.join(timeout=1)
