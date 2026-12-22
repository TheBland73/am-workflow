"""Offline unit tests for se.scheduler public API (Issue #142 / D-107)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from se.scheduler import (
    EXIT_BUDGET_PAUSED,
    EXIT_BUDGET_TERMINATED,
    EXIT_OK,
    EXIT_PAUSED,
    EXIT_TASK_FAILED,
    Budget,
    ExecutionResult,
    RunSpec,
    Scheduler,
    SchedulerConfig,
    TaskExecution,
    TaskSpec,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _ack(_: TaskExecution) -> ExecutionResult:
    return ExecutionResult(status="done")


def _events(state_dir: Path) -> list[dict[str, Any]]:
    path = state_dir / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _run_of(status: dict[str, Any], run_id: str) -> dict[str, Any]:
    for run in status["runs"]:
        if run["run_id"] == run_id:
            return run
    raise AssertionError(f"run {run_id!r} not in status")


def _drain_one(scheduler: Scheduler) -> str:
    dispatched = scheduler.dispatch(max_tasks=1)
    assert len(dispatched) == 1
    task = dispatched[0]
    scheduler.complete(task.run_id, task.task_id, _ack(task))
    return task.task_id


def test_enqueue_status_persist_and_validation(tmp_path: Path) -> None:
    state_dir = tmp_path / "sched"
    scheduler = Scheduler(
        state_dir,
        config=SchedulerConfig(
            max_concurrency=2, model_limits={"m": 1}, kind_limits={"coding": 1}, aging_steps=4
        ),
    )
    scheduler.enqueue(
        RunSpec(
            "r1",
            (TaskSpec("t1", model="m", kind="coding"), TaskSpec("t2", model="m", kind="coding")),
            priority=2,
            max_concurrency=1,
        )
    )
    queue_path = state_dir / "queue.json"
    assert queue_path.exists()
    raw = json.loads(queue_path.read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert raw["config"]["max_concurrency"] == 2
    assert list(raw["runs"]) == ["r1"]
    assert [t["task_id"] for t in raw["runs"]["r1"]["tasks"]] == ["t1", "t2"]
    assert sorted(p.name for p in state_dir.iterdir()) == ["queue.json"]

    with pytest.raises(ValueError):
        scheduler.enqueue(RunSpec("r1", (TaskSpec("t1"),)))
    with pytest.raises(ValueError):
        RunSpec("bad", ())
    with pytest.raises(ValueError):
        RunSpec("bad", (TaskSpec("t1"), TaskSpec("t1")))
    with pytest.raises(ValueError):
        RunSpec("bad", (TaskSpec("t1"),), max_concurrency=0)
    with pytest.raises(ValueError):
        Budget(max_tokens=1, on_exceed="kill")
    with pytest.raises(ValueError):
        SchedulerConfig(aging_steps=0)

    reloaded = Scheduler(state_dir)
    status = reloaded.status()
    assert status["config"]["max_concurrency"] == 2
    assert status["config"]["model_limits"] == {"m": 1}
    assert status["config"]["aging_steps"] == 4
    run = _run_of(status, "r1")
    assert run["status"] == "queued"
    assert [t["status"] for t in run["tasks"]] == ["queued", "queued"]
    assert reloaded.exit_code() == EXIT_OK


def test_global_per_run_model_and_kind_quotas_not_oversold(tmp_path: Path) -> None:
    scheduler = Scheduler(
        tmp_path,
        config=SchedulerConfig(
            max_concurrency=4,
            model_limits={"m1": 2, "m2": 4},
            kind_limits={"coding": 1},
            aging_steps=50,
        ),
    )
    scheduler.enqueue(
        RunSpec(
            "A",
            (
                TaskSpec("A1", model="m1", kind="coding"),
                TaskSpec("A2", model="m2", kind="testing"),
                TaskSpec("A3", model="m2", kind="testing"),
            ),
            max_concurrency=2,
        )
    )
    scheduler.enqueue(
        RunSpec(
            "B",
            (
                TaskSpec("B1", model="m1", kind="testing"),
                TaskSpec("B2", model="m2", kind="testing"),
            ),
            max_concurrency=1,
        )
    )
    first = scheduler.dispatch()
    assert {t.task_id for t in first} == {"A1", "A2", "B1"}
    status = scheduler.status()
    running = {t["task_id"]: (run["run_id"], t) for run in status["runs"] for t in run["tasks"]}
    active = [tid for tid, (_, t) in running.items() if t["status"] == "running"]
    assert len(active) == 3
    assert sum(1 for tid in active if running[tid][1]["model"] == "m1") == 2
    assert sum(1 for tid in active if running[tid][1]["kind"] == "coding") == 1
    assert sum(1 for tid in active if running[tid][0] == "A") == 2
    assert sum(1 for tid in active if running[tid][0] == "B") == 1
    assert scheduler.dispatch() == ()

    scheduler.complete("A", "A2", ExecutionResult(status="done"))
    refill = scheduler.dispatch()
    assert {t.task_id for t in refill} == {"A3"}
    status = scheduler.status()
    active = [
        t["task_id"] for run in status["runs"] for t in run["tasks"] if t["status"] == "running"
    ]
    assert sorted(active) == ["A1", "A3", "B1"]


def test_run_until_idle_real_concurrency_respects_all_quotas(tmp_path: Path) -> None:
    scheduler = Scheduler(
        tmp_path,
        config=SchedulerConfig(
            max_concurrency=4,
            model_limits={"m1": 2, "m2": 2},
            kind_limits={"coding": 4},
            aging_steps=50,
        ),
    )
    scheduler.enqueue(
        RunSpec(
            "A",
            tuple(TaskSpec(f"A{i}", model="m1", kind="coding") for i in range(1, 5)),
            max_concurrency=2,
        )
    )
    scheduler.enqueue(
        RunSpec(
            "B",
            tuple(TaskSpec(f"B{i}", model="m2", kind="coding") for i in range(1, 5)),
            max_concurrency=2,
        )
    )
    gate = threading.Event()
    lock = threading.Lock()
    active = {"total": 0, "A": 0, "B": 0, "m1": 0, "m2": 0, "coding": 0}
    peaks = dict(active)
    executed: list[str] = []

    def executor(task: TaskExecution) -> ExecutionResult:
        with lock:
            active["total"] += 1
            active[task.run_id] += 1
            active[task.model] += 1
            active[task.kind] += 1
            for key, value in active.items():
                peaks[key] = max(peaks[key], value)
            assert active["total"] <= 4
            assert active["A"] <= 2 and active["B"] <= 2
            assert active["m1"] <= 2 and active["m2"] <= 2
            assert active["coding"] <= 4
            executed.append(task.task_id)
            if active["total"] >= 4:
                gate.set()
        assert gate.wait(timeout=5), "引擎没有真正并发派发到全局配额 4"
        time.sleep(0.005)
        with lock:
            active["total"] -= 1
            active[task.run_id] -= 1
            active[task.model] -= 1
            active[task.kind] -= 1
        return ExecutionResult(status="done")

    assert scheduler.run_until_idle(executor, max_workers=4) == EXIT_OK
    assert len(executed) == 8
    assert peaks["total"] == 4
    assert peaks["A"] <= 2 and peaks["B"] <= 2
    assert peaks["m1"] <= 2 and peaks["m2"] <= 2
    status = scheduler.status()
    assert status["task_counts"] == {"done": 8}
    assert all(run["status"] == "completed" for run in status["runs"])


def test_priority_round_robin_and_aging_prevents_starvation(tmp_path: Path) -> None:
    scheduler = Scheduler(
        tmp_path / "rr", config=SchedulerConfig(max_concurrency=1, aging_steps=100)
    )
    scheduler.enqueue(RunSpec("A", (TaskSpec("A1"), TaskSpec("A2"))))
    scheduler.enqueue(RunSpec("B", (TaskSpec("B1"), TaskSpec("B2"))))
    order = [_drain_one(scheduler) for _ in range(4)]
    assert order == ["A1", "B1", "A2", "B2"]

    aging = Scheduler(tmp_path / "aging", config=SchedulerConfig(max_concurrency=1, aging_steps=1))
    aging.enqueue(RunSpec("H", tuple(TaskSpec(f"H{i}") for i in range(1, 11)), priority=3))
    aging.enqueue(RunSpec("L", (TaskSpec("L1"),), priority=0))
    seen = [_drain_one(aging) for _ in range(10)]
    assert seen.count("L1") == 1
    assert seen.index("L1") == 3


@pytest.mark.parametrize(
    ("budget", "result", "resource", "policy", "expected_code"),
    [
        (
            Budget(max_tokens=10, on_exceed="pause"),
            ExecutionResult(status="done", tokens=11),
            "tokens",
            "pause",
            EXIT_BUDGET_PAUSED,
        ),
        (
            Budget(max_cost=1.0, on_exceed="terminate"),
            ExecutionResult(status="done", cost=2.0),
            "cost",
            "terminate",
            EXIT_BUDGET_TERMINATED,
        ),
        (
            Budget(max_duration_s=1.0, on_exceed="pause"),
            ExecutionResult(status="done", duration_s=2.0),
            "duration_s",
            "pause",
            EXIT_BUDGET_PAUSED,
        ),
    ],
)
def test_budget_resource_policy_events_and_exit_code(
    tmp_path: Path,
    budget: Budget,
    result: ExecutionResult,
    resource: str,
    policy: str,
    expected_code: int,
) -> None:
    state_dir = tmp_path / f"{resource}-{policy}"
    scheduler = Scheduler(state_dir, config=SchedulerConfig(max_concurrency=1))
    scheduler.enqueue(RunSpec("r1", (TaskSpec("t1"), TaskSpec("t2")), budget=budget))
    calls: list[str] = []

    def executor(task: TaskExecution) -> ExecutionResult:
        calls.append(task.task_id)
        return result if task.task_id == "t1" else ExecutionResult(status="done")

    assert scheduler.run_until_idle(executor) == expected_code
    assert calls == ["t1"]
    status = scheduler.status()
    run = _run_of(status, "r1")
    gate = run["budget_exceeded"]
    assert gate["resource"] == resource
    assert gate["policy"] == policy
    assert gate["run_id"] == "r1"
    assert gate["task_id"] == "t1"
    if policy == "pause":
        assert status["paused"] is True
        assert run["tasks"][1]["status"] == "queued"
        scheduler.resume()
        resumed = scheduler.status()
        assert resumed["paused"] is False
        assert _run_of(resumed, "r1")["budget_exceeded"] is None
        assert _run_of(resumed, "r1")["tasks"][1]["status"] == "queued"
    else:
        assert status["paused"] is False
        assert run["status"] == "terminated"
        assert run["termination_reason"] == "budget"
        assert run["tasks"][1]["status"] == "terminated"
    events = [e for e in _events(state_dir) if e["type"] == "budget_exceeded"]
    assert len(events) == 1
    event = events[0]
    assert event["resource"] == resource
    assert event["policy"] == policy
    assert event["action"] == ("terminated" if policy == "terminate" else "paused")
    assert event["pre_dispatch"] is False
    assert event["used"] == getattr(result, resource)
    assert event["limit"] == getattr(budget, f"max_{resource}")


@pytest.mark.parametrize(
    ("policy", "expected_code", "expected_task_status"),
    [("pause", EXIT_BUDGET_PAUSED, "queued"), ("terminate", EXIT_BUDGET_TERMINATED, "terminated")],
)
def test_budget_attempts_blocks_before_overrun(
    tmp_path: Path, policy: str, expected_code: int, expected_task_status: str
) -> None:
    state_dir = tmp_path / f"attempts-{policy}"
    scheduler = Scheduler(state_dir, config=SchedulerConfig(max_concurrency=1))
    scheduler.enqueue(
        RunSpec(
            "r1",
            (TaskSpec("t1"), TaskSpec("t2")),
            budget=Budget(max_attempts=1, on_exceed=policy),
        )
    )
    calls: list[str] = []

    def executor(task: TaskExecution) -> ExecutionResult:
        calls.append(task.task_id)
        return ExecutionResult(status="done")

    code = scheduler.run_until_idle(executor)
    assert code == expected_code
    assert calls == ["t1"]
    status = scheduler.status()
    run = _run_of(status, "r1")
    assert run["usage"]["attempts"] == 1
    assert run["tasks"][1]["status"] == expected_task_status
    assert run["budget_exceeded"]["resource"] == "attempts"
    assert run["budget_exceeded"]["used"] == 2
    assert run["budget_exceeded"]["limit"] == 1
    event = [e for e in _events(state_dir) if e["type"] == "budget_exceeded"][-1]
    assert event["pre_dispatch"] is True
    assert event["resource"] == "attempts"
    assert event["action"] == ("terminated" if policy == "terminate" else "paused")


def test_budget_accumulates_until_second_completion(tmp_path: Path) -> None:
    state_dir = tmp_path / "accumulate"
    scheduler = Scheduler(state_dir, config=SchedulerConfig(max_concurrency=1))
    scheduler.enqueue(
        RunSpec(
            "r1",
            (TaskSpec("t1"), TaskSpec("t2")),
            budget=Budget(max_tokens=10, on_exceed="pause"),
        )
    )
    code = scheduler.run_until_idle(lambda _: ExecutionResult(status="done", tokens=6))
    assert code == EXIT_BUDGET_PAUSED
    status = scheduler.status()
    run = _run_of(status, "r1")
    assert status["paused"] is True
    assert status["task_counts"] == {"done": 2}
    assert run["usage"]["tokens"] == 12
    assert run["budget_exceeded"]["resource"] == "tokens"
    assert run["budget_exceeded"]["used"] == 12
    event = [e for e in _events(state_dir) if e["type"] == "budget_exceeded"][0]
    assert event["used"] == 12
    assert event["limit"] == 10
    assert event["action"] == "paused"
    assert event["pre_dispatch"] is False


def test_task_failure_and_executor_exception(tmp_path: Path) -> None:
    state_dir = tmp_path / "fail"
    scheduler = Scheduler(state_dir, config=SchedulerConfig(max_concurrency=1))
    scheduler.enqueue(RunSpec("r1", (TaskSpec("t1"), TaskSpec("t2"))))

    def executor(task: TaskExecution) -> ExecutionResult:
        if task.task_id == "t1":
            return ExecutionResult(status="failed")
        raise RuntimeError("executor boom")

    assert scheduler.run_until_idle(executor) == EXIT_TASK_FAILED
    run = _run_of(scheduler.status(), "r1")
    assert run["status"] == "failed"
    assert [task["status"] for task in run["tasks"]] == ["failed", "failed"]


def test_manual_pause_resume(tmp_path: Path) -> None:
    state_dir = tmp_path / "manual"
    scheduler = Scheduler(state_dir, config=SchedulerConfig(max_concurrency=1))
    scheduler.enqueue(RunSpec("A", (TaskSpec("A1"),)))
    scheduler.enqueue(RunSpec("B", (TaskSpec("B1"), TaskSpec("B2"))))
    scheduler.pause()
    assert scheduler.dispatch() == ()
    assert scheduler.run_until_idle(_ack) == EXIT_PAUSED
    status = scheduler.status()
    assert status["paused"] is True
    assert status["task_counts"] == {"queued": 3}
    scheduler.resume()
    assert scheduler.run_until_idle(_ack) == EXIT_OK
    status = scheduler.status()
    assert status["paused"] is False
    assert status["task_counts"] == {"done": 3}


def test_crash_recovery_does_not_duplicate_completed_tasks(tmp_path: Path) -> None:
    state_dir = tmp_path / "crash"
    scheduler = Scheduler(state_dir, config=SchedulerConfig(max_concurrency=1))
    scheduler.enqueue(RunSpec("crash-run", (TaskSpec("t1"), TaskSpec("t2"), TaskSpec("t3"))))
    script = (
        "import os, sys\n"
        "from se.scheduler import ExecutionResult, Scheduler\n"
        "s = Scheduler(sys.argv[1])\n"
        "first = s.dispatch()\n"
        "assert len(first) == 1 and first[0].task_id == 't1'\n"
        "s.complete(first[0].run_id, first[0].task_id, ExecutionResult(status='done', tokens=2))\n"
        "second = s.dispatch()\n"
        "assert len(second) == 1 and second[0].task_id == 't2'\n"
        "os._exit(9)\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(SRC), env.get("PYTHONPATH")) if p)
    proc = subprocess.run(
        [sys.executable, "-c", script, str(state_dir)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert proc.returncode == 9, proc.stderr
    assert json.loads((state_dir / "queue.json").read_text(encoding="utf-8"))

    recovered = Scheduler(state_dir)
    status = recovered.status()
    tasks = {t["task_id"]: t for t in _run_of(status, "crash-run")["tasks"]}
    assert tasks["t1"]["status"] == "done"
    assert tasks["t1"]["attempts"] == 1
    assert tasks["t1"]["usage"]["tokens"] == 2
    assert tasks["t2"]["status"] == "queued"
    assert tasks["t2"]["attempts"] == 1
    assert tasks["t3"]["status"] == "queued"
    assert tasks["t3"]["attempts"] == 0
    recovered_events = [e for e in _events(state_dir) if e["type"] == "queue_recovered"]
    assert len(recovered_events) == 1
    assert recovered_events[0]["tasks"] == [{"run_id": "crash-run", "task_id": "t2"}]

    executed: list[str] = []

    def executor(task: TaskExecution) -> ExecutionResult:
        executed.append(task.task_id)
        return ExecutionResult(status="done", tokens=1)

    assert recovered.run_until_idle(executor) == EXIT_OK
    assert executed == ["t2", "t3"]
    assert "t1" not in executed
    final = recovered.status()
    assert final["task_counts"] == {"done": 3}
    final_tasks = {t["task_id"]: t for t in _run_of(final, "crash-run")["tasks"]}
    assert final_tasks["t1"]["attempts"] == 1
    assert final_tasks["t2"]["attempts"] == 2
    assert final_tasks["t3"]["attempts"] == 1
    assert sorted(p.name for p in state_dir.iterdir()) == ["events.jsonl", "queue.json"]


def test_corrupt_or_unsupported_queue_state_is_rejected(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt"
    corrupt.mkdir()
    (corrupt / "queue.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        Scheduler(corrupt)
    unsupported = tmp_path / "unsupported"
    unsupported.mkdir()
    (unsupported / "queue.json").write_text(json.dumps({"version": 999}), encoding="utf-8")
    with pytest.raises(ValueError):
        Scheduler(unsupported)
