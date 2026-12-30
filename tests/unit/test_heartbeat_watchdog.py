"""T03: bounded heartbeat, real deadlines, and crash reconciliation."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from se import CliAgentExecutor, Orchestrator, load_config

ROOT = Path(__file__).resolve().parents[2]
TICKET = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}


def _writer(seconds: float = 0.0, ticks: int = 0) -> str:
    return (
        "import json, pathlib, sys, time\n"
        "request = json.loads(pathlib.Path(sys.argv[-1]).read_text(encoding='utf-8'))\n"
        "p = pathlib.Path(request['result_path'])\n"
        f"for i in range({ticks}):\n"
        "    print(f'progress {i}', flush=True)\n"
        "    time.sleep(0.055)\n"
        f"time.sleep({seconds})\n"
        "p.write_text(json.dumps({'files_modified': [], 'evidence': [], 'payload': {}, 'self_report': 'unit'}), encoding='utf-8')\n"
        "print('hello', flush=True)\n"
    )


def _alive(pid: int) -> bool:
    try:
        return (
            psutil.Process(pid).is_running()
            and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        )
    except psutil.Error:
        return False


def _view(result: dict[str, Any]) -> SimpleNamespace:
    view = SimpleNamespace(**result)
    if "timed_out" not in result:
        view.timed_out = False
    ok = (
        result.get("returncode") == 0
        and result.get("result") is not None
        and not result.get("timed_out", False)
    )
    view.kind = "success" if ok else "failed"
    return view


def _wait_dead(pid: int, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.03)
    return not _alive(pid)


def test_run_config_defaults_and_validation(tmp_path: Path) -> None:
    config = load_config(tmp_path / "missing.toml")
    assert config.run.heartbeat_interval_s == 1.0
    assert config.run.stall_timeout_s == 0.0
    bad = tmp_path / "bad.toml"
    bad.write_text("[run]\nheartbeat_interval_s = 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="heartbeat_interval_s"):
        load_config(bad)
    bad.write_text("[run]\nstall_timeout_s = -1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="stall_timeout_s"):
        load_config(bad)


def test_heartbeat_is_throttled_and_advisory_errors_are_ignored(tmp_path: Path) -> None:
    beats: list[dict[str, Any]] = []
    started = time.monotonic()
    outcome = _view(
        CliAgentExecutor(
            [sys.executable, "-c", _writer(0.24, ticks=4)],
            timeout_s=4,
            heartbeat_interval_s=0.06,
        ).run(TICKET, tmp_path / "run", on_heartbeat=beats.append)
    )
    elapsed = time.monotonic() - started
    assert outcome.kind == "success" and outcome.returncode == 0
    assert 2 <= len(beats) <= int(elapsed / 0.06) + 3
    assert beats[0]["phase"] == "running" and beats[0]["pid"] == outcome.pid
    assert all(
        {"pid", "phase", "observed_at", "elapsed_s", "remaining_s", "timeout_s"} <= beat.keys()
        for beat in beats
    )
    assert beats[-1]["remaining_s"] < beats[0]["remaining_s"]

    def failing(_: dict[str, Any]) -> None:
        raise OSError("advisory sink offline")

    outcome = _view(
        CliAgentExecutor(
            [sys.executable, "-c", _writer()], timeout_s=3, heartbeat_interval_s=0.05
        ).run(TICKET, tmp_path / "raise", on_heartbeat=failing)
    )
    assert outcome.kind == "success" and outcome.returncode == 0


def test_execution_and_no_progress_deadlines_are_distinct(tmp_path: Path) -> None:
    beats: list[dict[str, Any]] = []
    started = time.monotonic()
    outcome = _view(
        CliAgentExecutor(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout_s=0.3,
            heartbeat_interval_s=0.05,
        ).run(TICKET, tmp_path / "exec", on_heartbeat=beats.append)
    )
    assert time.monotonic() - started < 4
    assert outcome.timed_out and outcome.timeout_kind == "execution"
    assert outcome.timeout_s == 0.3 and outcome.returncode != 0
    assert len(beats) <= 12

    started = time.monotonic()
    stalled = _view(
        CliAgentExecutor(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout_s=5,
            heartbeat_interval_s=0.05,
            stall_timeout_s=0.24,
        ).run(TICKET, tmp_path / "stall")
    )
    assert time.monotonic() - started < 4
    assert stalled.timed_out and stalled.timeout_kind == "stall"
    assert stalled.timeout_s == 0.24

    quiet = _view(
        CliAgentExecutor([sys.executable, "-c", _writer(0.32)], timeout_s=2, stall_timeout_s=0).run(
            TICKET, tmp_path / "quiet"
        )
    )
    assert quiet.kind == "success" and not quiet.timed_out

    progress = _view(
        CliAgentExecutor(
            [sys.executable, "-c", _writer(ticks=6)],
            timeout_s=2,
            stall_timeout_s=0.28,
            heartbeat_interval_s=0.04,
        ).run(TICKET, tmp_path / "progress")
    )
    assert progress.kind == "success" and not progress.timed_out


def test_result_landing_at_kill_boundary_is_not_discarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from se.runtime._internal import cli_agent

    original = cli_agent._kill_tree_and_wait

    def boundary(process: subprocess.Popen[bytes], job: Any, identities: Any) -> None:
        if process.poll() is None:
            process.wait(timeout=3)

    monkeypatch.setattr(cli_agent, "_kill_tree_and_wait", boundary)
    outcome = _view(
        CliAgentExecutor(
            [sys.executable, "-c", _writer(0.22)], timeout_s=0.1, heartbeat_interval_s=0.03
        ).run(TICKET, tmp_path / "boundary")
    )
    assert outcome.kind == "success" and outcome.returncode == 0
    assert not outcome.timed_out
    assert outcome.result["self_report"] == "unit"
    assert original is not boundary


def test_timeout_reaps_termination_ignoring_child_and_grandchild(tmp_path: Path) -> None:
    leader_file = tmp_path / "leader.json"
    tree_file = tmp_path / "tree.json"
    grandchild = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    )
    child = (
        "import json, os, pathlib, signal, subprocess, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "p = subprocess.Popen([sys.executable, '-c', " + repr(grandchild) + "])\n"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps({'child': os.getpid(), 'grandchild': p.pid}), encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    leader = (
        "import json, os, pathlib, subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', " + repr(child) + ", sys.argv[2]])\n"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps({'leader': os.getpid()}), encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    executor = CliAgentExecutor(
        [sys.executable, "-c", leader, str(leader_file), str(tree_file)],
        timeout_s=0.8,
        heartbeat_interval_s=0.05,
    )
    outcome = _view(executor.run(TICKET, tmp_path / "tree"))
    assert outcome.timed_out and outcome.returncode != 0
    assert outcome.pid is not None and _wait_dead(outcome.pid)
    recorded = json.loads(leader_file.read_text(encoding="utf-8"))
    descendants = json.loads(tree_file.read_text(encoding="utf-8"))
    for pid in (recorded["leader"], descendants["child"], descendants["grandchild"]):
        assert _wait_dead(int(pid)), f"task descendant {pid} survived timeout"


def _seed_crashed_run(
    tmp_path: Path, pid: int, create_time: Any, include_identity: bool = True
) -> tuple[Orchestrator, Path]:
    def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("no dispatch expected during recovery")

    config = load_config(tmp_path / "missing.toml")
    orch = Orchestrator(tmp_path / "runs", config=config, executor=never, probe=lambda *_: 0)
    run_dir = orch.start("recover", tickets=[dict(TICKET)])
    assert run_dir is not None
    path = run_dir / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["status"] = "running"
    state["queue"] = []
    for item in state["tickets"]:
        item["status"] = "RUNNING"
    for item in state["tasks"]:
        item["status"] = "RUNNING"
    entry: dict[str, Any] = {
        "ticket_id": TICKET["id"],
        "task_id": TICKET["task_id"],
        "pid": pid,
        "phase": "running",
        "started_at": "2026-12-24T00:00:00+00:00",
        "last_activity_at": "2026-12-24T00:00:01+00:00",
        "deadline_at": "2026-12-24T01:00:00+00:00",
    }
    if include_identity:
        entry["pid_create_time"] = create_time
    state["running"] = [entry]
    state["seq"] = int(state.get("seq", 0)) + 1
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    hb = run_dir / "logs" / TICKET["id"] / "heartbeat.json"
    hb.parent.mkdir(parents=True, exist_ok=True)
    hb.write_text("{}", encoding="utf-8")
    return orch, run_dir


def _read_state(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    text = (run_dir / "events.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_reconcile_stops_verified_live_orphan_once_and_cleans_heartbeat(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        created = psutil.Process(child.pid).create_time()
        orch, run_dir = _seed_crashed_run(tmp_path, child.pid, created)
        orch.run_once(run_dir)
        assert _wait_dead(child.pid)
        state = _read_state(run_dir)
        assert state["status"] == "needs_human" and state["running"] == [] and state["queue"] == []
        ticket = state["tickets"][0]
        task = state["tasks"][0]
        assert ticket["status"] == "FAILED" and task["status"] == "NEEDS_HUMAN"
        assert (
            ticket["outcome"] == "FAIL_INTERRUPTED" and ticket["failure_code"] == "orphaned_running"
        )
        assert ticket["retryable"] is False and task["retryable"] is False
        assert not (run_dir / "logs" / TICKET["id"] / "heartbeat.json").exists()
        events = _events(run_dir)
        reconciled = [e for e in events if e.get("event") == "run_reconciled"]
        assert len(reconciled) == 1
        assert reconciled[0]["reports"][0]["reason"] == "live_orphan_stopped"
        assert any(e.get("event") == "run_status_changed" for e in events)
        snapshot = (run_dir / "state.json").read_bytes()
        orch.run_once(run_dir)
        orch.run_once(run_dir)
        assert (run_dir / "state.json").read_bytes() == snapshot
    finally:
        child.kill()
        child.wait(timeout=3)


def test_reconcile_never_kills_reused_pid_or_legacy_pid(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        created = psutil.Process(child.pid).create_time()
        orch, run_dir = _seed_crashed_run(tmp_path / "reuse", child.pid, created - 123.0)
        orch.run_once(run_dir)
        assert _alive(child.pid)
        state = _read_state(run_dir)
        assert state["tickets"][0]["status"] == "FAILED"
        report = [e for e in _events(run_dir) if e.get("event") == "run_reconciled"][-1]["reports"][
            0
        ]
        assert (
            report["reason"] == "pid_reused"
            and report["stopped"] is False
            and report["alive"] is True
        )

        orch, run_dir = _seed_crashed_run(
            tmp_path / "legacy", child.pid, None, include_identity=False
        )
        orch.run_once(run_dir)
        assert _alive(child.pid)
        report = [e for e in _events(run_dir) if e.get("event") == "run_reconciled"][-1]["reports"][
            0
        ]
        assert report["reason"] == "unverified_legacy_pid" and report["stopped"] is False
    finally:
        child.kill()
        child.wait(timeout=3)


def test_reconcile_dead_and_recordless_running_are_healed(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=3)
    orch, run_dir = _seed_crashed_run(tmp_path / "dead", child.pid, 1.0)
    orch.run_once(run_dir)
    state = _read_state(run_dir)
    report = [e for e in _events(run_dir) if e.get("event") == "run_reconciled"][-1]["reports"][0]
    assert report["reason"] == "process_missing"
    assert state["tickets"][0]["status"] == "FAILED" and state["running"] == []

    orch, run_dir = _seed_crashed_run(tmp_path / "recordless", child.pid, 1.0)
    state = _read_state(run_dir)
    state["running"] = []
    state["seq"] += 1
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    orch.run_once(run_dir)
    healed = _read_state(run_dir)
    report = [e for e in _events(run_dir) if e.get("event") == "run_reconciled"][-1]["reports"][0]
    assert report["reason"] == "running_without_pid_record"
    assert healed["tickets"][0]["status"] == "FAILED" and healed["status"] == "needs_human"


def test_orchestrator_heartbeat_is_live_without_rewriting_state_and_timeout_recovers_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[run]\nheartbeat_interval_s = 0.05\n", encoding="utf-8")
    config = load_config(config_path)
    executor = CliAgentExecutor(
        [sys.executable, "-c", _writer(ticks=9)],
        timeout_s=4,
        heartbeat_interval_s=0.05,
    )
    orch = Orchestrator(tmp_path / "runs", config=config, executor=executor, probe=lambda *_: 0)
    run_dir = orch.start("live", tickets=[dict(TICKET, kind="doc")])
    assert run_dir is not None
    thread = threading.Thread(target=lambda: orch.run_once(run_dir))
    thread.start()
    beat_snapshots: list[dict[str, Any]] = []
    state_snapshots: set[bytes] = set()
    hb = run_dir / "logs" / TICKET["id"] / "heartbeat.json"
    deadline = time.monotonic() + 6
    while thread.is_alive() and time.monotonic() < deadline:
        if hb.exists():
            try:
                beat = json.loads(hb.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                beat = None
            if beat and (
                not beat_snapshots or beat["observed_at"] != beat_snapshots[-1]["observed_at"]
            ):
                beat_snapshots.append(beat)
                state_snapshots.add((run_dir / "state.json").read_bytes())
        time.sleep(0.015)
    thread.join(8)
    assert not thread.is_alive()
    assert len(beat_snapshots) >= 2
    assert len(state_snapshots) == 1
    assert len({beat["observed_at"] for beat in beat_snapshots}) >= 2
    assert all(
        {"ticket_id", "task_id", "pid", "observed_at", "last_activity_at", "deadline_at", "phase"}
        <= beat.keys()
        for beat in beat_snapshots
    )
    assert all(beat["pid"] not in (None, os_getpid()) for beat in beat_snapshots)
    state = _read_state(run_dir)
    assert state["tickets"][0]["status"] == "DONE" and state["tasks"][0]["status"] == "DONE"
    assert state["running"] == [] and state["queue"] == [] and not hb.exists()

    timed = CliAgentExecutor(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout_s=0.24,
        heartbeat_interval_s=0.05,
    )
    orch = Orchestrator(
        tmp_path / "runs",
        config=config,
        executor=timed,
        probe=lambda *_: (_ for _ in ()).throw(AssertionError("probe must not run after timeout")),
    )
    run_dir = orch.start("timeout", tickets=[dict(TICKET)])
    assert run_dir is not None
    store = orch._store
    original_write = store._write
    armed = {"fail": True}

    def flaky(target: Path, state: dict[str, Any]) -> None:
        if armed["fail"] and state.get("status") == "needs_human" and not state.get("running"):
            armed["fail"] = False
            raise OSError("transient state storage failure")
        original_write(target, state)

    monkeypatch.setattr(store, "_write", flaky)
    orch.run_once(run_dir)
    assert armed["fail"] is False
    state = _read_state(run_dir)
    ticket = state["tickets"][0]
    attempt = state["tasks"][0]["attempts"][0]
    assert ticket["status"] == "FAILED" and attempt["outcome"] == "FAIL_TIMEOUT"
    assert ticket["failure_class"] == "transient" and ticket["failure_code"] == "timeout"
    assert ticket["retryable"] is True and ticket["will_retry"] is False
    assert ticket["timeout_kind"] == "execution" and attempt["timeout_kind"] == "execution"
    assert ticket["timeout_s"] == 0.24 and attempt["timeout_s"] == 0.24
    assert state["last_failure"]["outcome"] == "FAIL_TIMEOUT"
    assert state["status"] == "needs_human" and state["running"] == []
    events = _events(run_dir)
    assert sum(e.get("event") == "ticket_dispatched" for e in events) == 1
    assert (
        sum(e.get("event") == "run_status_changed" and e.get("to") == "needs_human" for e in events)
        == 1
    )
    assert not (run_dir / "logs" / TICKET["id"] / "heartbeat.json").exists()


def test_pause_kill_running_races_timeout_to_one_authoritative_result(
    tmp_path: Path,
) -> None:
    import os

    config = load_config(tmp_path / "missing.toml")
    executor = CliAgentExecutor(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout_s=0.32,
        heartbeat_interval_s=0.03,
    )
    orch = Orchestrator(tmp_path / "runs", config=config, executor=executor, probe=lambda *_: 0)
    run_dir = orch.start("race", tickets=[dict(TICKET, kind="doc")])
    assert run_dir is not None
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)

    def request_late_pause() -> None:
        deadline = time.monotonic() + 3
        hb = run_dir / "logs" / TICKET["id"] / "heartbeat.json"
        while not hb.exists() and time.monotonic() < deadline:
            time.sleep(0.005)
        time.sleep(0.29)
        temp = control / ".race.tmp"
        temp.write_text(json.dumps({"type": "pause", "kill_running": True}), encoding="utf-8")
        os.replace(temp, control / "race-pause.json")

    requester = threading.Thread(target=request_late_pause)
    requester.start()
    try:
        orch.run_once(run_dir)
    finally:
        requester.join(4)
    assert not requester.is_alive()
    # Drain a pause that landed just after the winning timeout committed.
    orch.run_once(run_dir)
    state = _read_state(run_dir)
    ticket = state["tickets"][0]
    task = state["tasks"][0]
    outcome = task["attempts"][0]["outcome"]
    assert outcome in {"FAIL_TIMEOUT", "FAIL_INTERRUPTED"}
    assert state["last_failure"]["outcome"] == outcome
    assert len(task["attempts"]) == 1
    assert task["status"] == (ticket["status"] or "") or ticket["status"] == "NEEDS_HUMAN"
    assert ticket["status"] == task["status"]
    assert state["running"] == [] and state["queue"] == []
    assert not (run_dir / "logs" / TICKET["id"] / "heartbeat.json").exists()
    assert not (control / "race-pause.json").exists()
    events = _events(run_dir)
    assert sum(event.get("event") == "ticket_finished" for event in events) == 1
    assert sum(event.get("event") == "ticket_dispatched" for event in events) == 1
    if outcome == "FAIL_TIMEOUT":
        assert ticket["status"] == task["status"] == "FAILED"
        assert ticket["failure_class"] == "transient" and ticket["failure_code"] == "timeout"
        assert ticket["timeout_kind"] == "execution" and ticket["retryable"] is True
    else:
        assert ticket["status"] == task["status"] == "NEEDS_HUMAN"
        assert ticket["failure_code"] == "interrupted" and ticket["retryable"] is False


def os_getpid() -> int:
    import os

    return os.getpid()
