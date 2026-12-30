"""Unit: #36 pause kill_running interrupts a running CLI child tree."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import psutil
import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import CliAgentExecutor, PlanningExecutor
import se.usage as usage_module
from se.usage import load_usage

pytestmark = pytest.mark.unit

TICKET = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}

PARENT_SCRIPT = r"""
import json, os, subprocess, sys, time
from pathlib import Path

pid_file = Path(sys.argv[1])
gc_file = Path(str(pid_file) + ".gc")
child = subprocess.Popen(
    [sys.executable, str(Path(__file__).with_name("child.py")), str(gc_file)]
)
deadline = time.time() + 15
while time.time() < deadline and not gc_file.is_file():
    time.sleep(0.02)
raw = gc_file.read_text(encoding="utf-8").strip() if gc_file.is_file() else ""
info = {
    "parent": os.getpid(),
    "child": child.pid,
    "grandchild": int(raw) if raw.isdigit() else 0,
}
temp = Path(str(pid_file) + ".tmp")
temp.write_text(json.dumps(info), encoding="utf-8")
os.replace(temp, pid_file)
time.sleep(60)
"""

CHILD_SCRIPT = r"""
import subprocess, sys, time
from pathlib import Path

gc_file = Path(sys.argv[1])
grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
gc_file.write_text(str(grandchild.pid), encoding="utf-8")
time.sleep(60)
"""

BOUNDARY_SCRIPT = r"""
import json, os, sys, time
from pathlib import Path

pid_file = Path(sys.argv[1])
trigger = Path(sys.argv[2])
request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
pid_file.write_text(str(os.getpid()), encoding="utf-8")
deadline = time.time() + 20
while time.time() < deadline and not trigger.is_file():
    time.sleep(0.01)
Path(request["result_path"]).write_text(
    json.dumps(
        {
            "envelope": {
                "files_modified": [],
                "evidence": [],
                "payload": {},
                "self_report": "normal-completion",
            }
        }
    ),
    encoding="utf-8",
)
"""


def _alive(pid: int) -> bool:
    try:
        proc = psutil.Process(pid)
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _kill_pids(pids: Sequence[int]) -> None:
    for pid in pids:
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass


def _wait_dead(pids: Sequence[int], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(_alive(pid) for pid in pids):
            return True
        time.sleep(0.05)
    return False


def test_cli_agent_on_poll_kills_parent_child_and_grandchild(tmp_path: Path) -> None:
    parent = tmp_path / "parent.py"
    parent.write_text(PARENT_SCRIPT, encoding="utf-8")
    (tmp_path / "child.py").write_text(CHILD_SCRIPT, encoding="utf-8")
    pid_file = tmp_path / "pids.json"
    pids: list[int] = []
    try:
        executor = CliAgentExecutor([sys.executable, str(parent), str(pid_file)], timeout_s=30)

        def on_poll() -> bool:
            if not pid_file.is_file():
                return False
            try:
                info = json.loads(pid_file.read_text(encoding="utf-8"))
            except ValueError:
                return False
            pids.extend(
                int(info[key]) for key in ("parent", "child", "grandchild") if info.get(key)
            )
            return bool(pids)

        started = time.monotonic()
        outcome = executor.run(TICKET, tmp_path / "run", on_poll=on_poll)
        assert outcome.get("interrupted") is True
        assert time.monotonic() - started < 15
        assert len(pids) == 3
        assert not any(_alive(pid) for pid in pids), [pid for pid in pids if _alive(pid)]
    finally:
        _kill_pids(pids)


NORMAL_ORPHAN_SCRIPT = r"""
import subprocess, sys
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
Path(sys.argv[1]).write_text(str(child.pid), encoding="utf-8")
"""


def test_cli_agent_normal_exit_drains_orphaned_descendant(tmp_path: Path) -> None:
    script = tmp_path / "orphan.py"
    script.write_text(NORMAL_ORPHAN_SCRIPT, encoding="utf-8")
    pid_file = tmp_path / "child.pid"
    executor = CliAgentExecutor([sys.executable, str(script), str(pid_file)], timeout_s=10)
    outcome = executor.run(TICKET, tmp_path / "run")
    child = int(pid_file.read_text(encoding="utf-8").strip())
    try:
        assert outcome["returncode"] == 0 and not outcome.get("interrupted")
        assert not _alive(child), f"orphan descendant {child} still alive after return"
    finally:
        if _alive(child):
            _kill_pids([child])


def test_on_poll_completion_boundary_keeps_normal_result(tmp_path: Path) -> None:
    script = tmp_path / "boundary.py"
    script.write_text(BOUNDARY_SCRIPT, encoding="utf-8")
    pid_file = tmp_path / "boundary.pid"
    trigger = tmp_path / "boundary.trigger"

    def on_poll() -> bool:
        if not pid_file.is_file():
            return False
        trigger.write_text("go", encoding="utf-8")
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            proc = psutil.Process(pid)
            return proc.status() == psutil.STATUS_ZOMBIE
        except (ValueError, psutil.Error):
            return True

    executor = CliAgentExecutor(
        [sys.executable, str(script), str(pid_file), str(trigger)], timeout_s=30
    )
    outcome = executor.run(TICKET, tmp_path / "run", on_poll=on_poll)
    assert not outcome.get("interrupted")
    assert outcome["returncode"] == 0
    assert outcome["result"]["self_report"] == "normal-completion"


class _PollExecutor:
    """Publishes control commands one per poll and reports cancellation."""

    def __init__(self, commands: Sequence[tuple[str, Mapping[str, Any]]]) -> None:
        self._commands = list(commands)
        self.polls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
        on_poll: Any = None,
    ) -> Mapping[str, Any]:
        del ticket
        if on_start is not None:
            on_start(os.getpid())
        control = run_dir / "control"
        control.mkdir(parents=True, exist_ok=True)
        for name, payload in self._commands:
            temp = control / f".{name}.tmp"
            temp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(temp, control / name)
            self.polls += 1
            if on_poll is not None and on_poll():
                return {"interrupted": True, "returncode": 1, "result": None, "pid": os.getpid()}
        return {
            "returncode": 0,
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": {},
                "self_report": "unit",
            },
            "pid": os.getpid(),
        }


def _orchestrator(tmp_path: Path, executor: Any, probe: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=executor,
        probe=probe,
    )


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_pause_without_kill_running_finishes_current_ticket(tmp_path: Path) -> None:
    calls: list[str] = []

    def probe(ticket: Mapping[str, Any], run_dir: Path) -> int:
        del ticket, run_dir
        calls.append("probe")
        return 0

    doc_ticket = dict(TICKET, kind="doc", role="pm")
    orchestrator = _orchestrator(
        tmp_path,
        _PollExecutor([("001-pause.json", {"type": "pause", "kill_running": False})]),
        probe,
    )
    run_dir = orchestrator.start("graceful", tickets=[doc_ticket])
    result = orchestrator.run_once()
    assert result is not None
    assert result["status"] == "DONE" and result["outcome"] == "PASS"
    assert calls == ["probe"]
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "paused"
    assert state["running"] == []
    assert state["tickets"][0]["status"] == "DONE"
    assert state["tasks"][0]["attempts"][0]["outcome"] == "PASS"
    assert not [e for e in _events(run_dir) if e.get("status") == "INTERRUPTED"]


@pytest.mark.parametrize(
    "commands",
    [
        [("001-pause.json", {"type": "pause", "kill_running": True})],
        [
            ("001-pause.json", {"type": "pause", "kill_running": False}),
            ("002-pause.json", {"type": "pause", "kill_running": True}),
        ],
    ],
)
def test_pause_kill_running_interrupts_without_probe(
    tmp_path: Path, commands: list[tuple[str, Mapping[str, Any]]]
) -> None:
    calls: list[str] = []

    def probe(ticket: Mapping[str, Any], run_dir: Path) -> int:
        del ticket, run_dir
        calls.append("probe")
        return 0

    orchestrator = _orchestrator(tmp_path, _PollExecutor(commands), probe)
    run_dir = orchestrator.start("kill", tickets=[TICKET])
    result = orchestrator.run_once()
    assert result is not None
    assert result["status"] == "INTERRUPTED"
    assert result["outcome"] == "FAIL_INTERRUPTED"
    assert calls == []
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "paused"
    assert state["running"] == []
    task = state["tasks"][0]
    assert task["attempt"] == 1
    assert [item["outcome"] for item in task["attempts"]] == ["FAIL_INTERRUPTED"]
    assert state["tickets"][0]["status"] == "INTERRUPTED"
    events = _events(run_dir)
    assert any(
        e.get("event") == "ticket_finished"
        and e.get("status") == "INTERRUPTED"
        and e.get("attempt") == 1
        for e in events
    )
    assert any(e.get("outcome") == "FAIL_INTERRUPTED" for e in events)
    assert not any(e.get("status") == "DONE" for e in events if e.get("event") == "ticket_finished")


class _TrackingGit:
    """Fake GitAdapter recording whether worktree removal precedes the seal."""

    def __init__(self, manifest_path: Path) -> None:
        self._manifest_path = manifest_path
        self.removed: list[tuple[str, Any]] = []

    def remove_worktree(self, path: str | Path) -> None:
        sealed_at = None
        try:
            manifest = json.loads(self._manifest_path.read_text(encoding="utf-8"))
            sealed_at = manifest.get("sealed_at")
        except (OSError, ValueError):
            pass
        self.removed.append((str(path), sealed_at))
        shutil.rmtree(path, ignore_errors=True)


class _RejectDuringRunExecutor:
    """First attempt fails to create NEEDS_HUMAN; second submits reject mid-run."""

    def __init__(self) -> None:
        self.calls = 0
        self.cancelled: bool | None = None
        self.pending_during_run: tuple[bool, bool, Any] | None = None

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
        on_poll: Any = None,
    ) -> Mapping[str, Any]:
        del ticket
        if on_start is not None:
            on_start(os.getpid())
        self.calls += 1
        if self.calls == 1:
            return {"returncode": 1, "result": None, "pid": os.getpid()}
        control = run_dir / "control"
        control.mkdir(parents=True, exist_ok=True)
        temp = control / ".reject.tmp"
        temp.write_text(
            json.dumps(
                {
                    "type": "adjudicate",
                    "task_id": "T1.1",
                    "decision": "reject",
                    "reason": "reject while independent ticket runs",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        os.replace(temp, control / "001-reject.json")
        cancelled = on_poll() if on_poll is not None else False
        self.cancelled = cancelled
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.pending_during_run = (
            (control / "001-reject.json").is_file(),
            (control / "done" / "001-reject.json").is_file(),
            manifest.get("sealed_at"),
        )
        if cancelled:
            return {"interrupted": True, "returncode": 1, "result": None, "pid": os.getpid()}
        return {
            "returncode": 0,
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": {},
                "self_report": "should not be used",
            },
            "pid": os.getpid(),
        }


def test_reject_during_active_child_cancels_then_cleans_before_seal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = tmp_path / "worktrees" / "T2.1-a1-N_code"
    worktree.mkdir(parents=True)
    (worktree / "marker.txt").write_text("keep", encoding="utf-8")
    t1 = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "doc",
        "role": "pm",
        "executor": "cli",
    }
    t2 = dict(TICKET, id="T2.1-a1-N_code", task_id="T2.1", worktree=str(worktree))
    executor = _RejectDuringRunExecutor()
    runs_dir = tmp_path / "runs"
    git = _TrackingGit(runs_dir)
    orchestrator = Orchestrator(
        runs_dir,
        config=load_config(tmp_path / "missing.toml"),
        executor=executor,
        probe=lambda ticket, run_dir: 0,
        git=git,
    )
    run_dir = orchestrator.start("deferred reject", tickets=[t1, t2])
    git._manifest_path = run_dir / "manifest.json"
    # #157 QA: observe whether the usage record is written before the run seals.
    sealed_at_at_record: list[str | None] = []
    real_record_usage = usage_module.record_usage

    def spy_record_usage(*args: Any, **kwargs: Any) -> dict[str, Any]:
        record = real_record_usage(*args, **kwargs)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        sealed_at_at_record.append(manifest.get("sealed_at"))
        return record

    monkeypatch.setattr(usage_module, "record_usage", spy_record_usage)
    assert orchestrator.run_once() is not None
    error: Exception | None = None
    try:
        orchestrator.run_once()
    except Exception as exc:
        error = exc
    assert error is not None
    assert executor.calls == 2
    assert executor.cancelled is True
    assert executor.pending_during_run == (True, False, None)
    control = run_dir / "control"
    assert not (control / "001-reject.json").exists()
    assert (control / "done" / "001-reject.json").is_file()
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert state["running"] == []
    assert manifest["sealed_at"]
    t2_ticket = next(item for item in state["tickets"] if item["task_id"] == "T2.1")
    assert t2_ticket["status"] == "FAILED"
    assert not worktree.exists()
    assert git.removed == [(str(worktree), None)]
    events = _events(run_dir)
    assert events[-1]["event"] == "run_failed"
    assert events[-1]["phase"] == "human_reject"
    assert int(state["seq"]) <= int(events[-1]["seq"])
    assert not any(
        event.get("task_id") == "T2.1"
        and event.get("event") == "ticket_finished"
        and event.get("status") == "DONE"
        for event in events
    )
    # #157: the interrupted T2.1 execution must still get its one usage record.
    records = load_usage(run_dir)
    assert len(records) == executor.calls == 2
    assert [record["ticket"] for record in records] == [t1["id"], t2["id"]]
    assert records[1]["error_code"] == "interrupted"
    assert records[1]["status"] == "unavailable"
    # Both records (including the interrupted T2.1) were written while the run
    # was still unsealed; a further run_once() after the seal writes nothing.
    assert sealed_at_at_record == [None, None]
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["sealed_at"]
    sealed_bytes = {name: (run_dir / name).read_bytes() for name in ("usage.jsonl", "usage.json")}
    assert orchestrator.run_once() is None
    assert {
        name: (run_dir / name).read_bytes() for name in ("usage.jsonl", "usage.json")
    } == sealed_bytes


def test_control_consumption_failure_still_records_the_interrupted_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#157 QA B1 residue: a raising ``_consume_control`` must not lose the record."""
    worktree = tmp_path / "worktrees" / "T2.1-a1-N_code"
    worktree.mkdir(parents=True)
    (worktree / "marker.txt").write_text("keep", encoding="utf-8")
    t1 = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "doc",
        "role": "pm",
        "executor": "cli",
    }
    t2 = dict(TICKET, id="T2.1-a1-N_code", task_id="T2.1", worktree=str(worktree))
    executor = _RejectDuringRunExecutor()
    runs_dir = tmp_path / "runs"
    git = _TrackingGit(runs_dir)
    orchestrator = Orchestrator(
        runs_dir,
        config=load_config(tmp_path / "missing.toml"),
        executor=executor,
        probe=lambda ticket, run_dir: 0,
        git=git,
    )
    run_dir = orchestrator.start("reject seal error", tickets=[t1, t2])
    git._manifest_path = run_dir / "manifest.json"
    assert orchestrator.run_once() is not None

    def boom(self: Any, run_dir: Path, sealed_at: str) -> None:
        raise OSError("seal exploded 157")

    monkeypatch.setattr(Orchestrator, "_seal", boom)
    with pytest.raises(OSError, match="seal exploded 157"):
        orchestrator.run_once()
    records = load_usage(run_dir)
    assert [record["ticket"] for record in records] == [t1["id"], t2["id"]]
    assert records[1]["error_code"] == "interrupted"
    assert (
        json.loads((run_dir / "manifest.json").read_text(encoding="utf-8")).get("sealed_at") is None
    )


def test_run_terminated_after_poll_records_interrupted_usage(tmp_path: Path) -> None:
    """An on_poll terminal state still maps the returned outcome's error code."""

    class _TerminalOnPoll(Orchestrator):
        def _consume_control(
            self,
            run_dir: Path,
            state: dict[str, Any],
            *,
            only_pause: bool = False,
        ) -> None:
            if only_pause:
                state["status"] = "failed"
                return
            super()._consume_control(run_dir, state, only_pause=only_pause)

    class _InterruptingExecutor:
        def run(
            self,
            ticket: Mapping[str, Any],
            run_dir: Path,
            *,
            on_start: Any = None,
            on_poll: Any = None,
        ) -> Mapping[str, Any]:
            del ticket, run_dir
            if on_start is not None:
                on_start(os.getpid())
            assert on_poll is not None and on_poll() is True
            return {"interrupted": True, "returncode": 1, "result": None, "pid": os.getpid()}

    orchestrator = _TerminalOnPoll(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_InterruptingExecutor(),
        probe=lambda ticket, run_dir: 0,
    )
    run_dir = orchestrator.start(
        "terminal during poll", tickets=[dict(TICKET, kind="doc", role="pm")]
    )
    with pytest.raises(Exception) as excinfo:
        orchestrator.run_once()
    assert type(excinfo.value).__name__ == "_RunTerminated"
    records = load_usage(run_dir)
    assert len(records) == 1
    assert records[0]["seq"] == 1
    assert records[0]["error_code"] == "interrupted"


class _TwoTaskPlanner(PlanningExecutor):
    """Inject a dependent T2.1 into the deterministic planning task.md."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] not in {"P-TASK", "P-TEST"}:
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        document = str(payload["document"])
        if ticket["task_id"] == "P-TASK":
            old = (
                "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
                "retry-limit: 3; scope: app -->"
            )
            new = (
                "- [ ] T1.1 创建 app <!-- id: T1.1; kind: coding; deps: -; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
                "retry-limit: 1; scope: app -->\n"
                "\n## Phase 2\n\n"
                "- [ ] T2.1 创建 lib <!-- id: T2.1; kind: coding; deps: T1.1; "
                "design-section: 2; test-cases: TC-02; allowed-files: src/lib.py; "
                "retry-limit: 3; scope: lib -->"
            )
            assert old in document
            payload["document"] = document.replace(old, new)
        else:
            payload["document"] = document + (
                "\n### TC-02\n\nrequirement: REQ-01\npreconditions: 临时目录\n"
                "input: T2.1\nexpected: src/lib.py 存在\n"
                'deploy_cmd: python -c "import sys; sys.exit(0)"\n'
                'probe_cmd: python -c "import pathlib, sys; '
                "sys.exit(0 if pathlib.Path('src/lib.py').is_file() else 1)\"\n"
            )
        result["payload"] = payload
        return dict(outcome, result=result)


class _PauseKillExecutor:
    """Submit pause(kill_running:true) during the first coding attempt."""

    def __init__(self) -> None:
        self.calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
        on_poll: Any = None,
    ) -> Mapping[str, Any]:
        del ticket
        if on_start is not None:
            on_start(os.getpid())
        self.calls += 1
        control = run_dir / "control"
        control.mkdir(parents=True, exist_ok=True)
        temp = control / ".pause.tmp"
        temp.write_text(json.dumps({"type": "pause", "kill_running": True}), encoding="utf-8")
        os.replace(temp, control / "001-pause.json")
        assert on_poll is not None and on_poll() is True
        return {"interrupted": True, "returncode": 1, "result": None, "pid": os.getpid()}


def test_paused_kill_exhaustion_persists_downstream_blocked(tmp_path: Path) -> None:
    executor = _PauseKillExecutor()
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=_TwoTaskPlanner(),
        doc_verify=PlanningExecutor.verify,
        executor=executor,
        probe=lambda ticket, run_dir: 0,
    )
    run_dir = orchestrator.run_to_completion("paused downstream")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    tasks = {item["id"]: item for item in state["tasks"]}
    assert executor.calls == 1
    assert state["status"] == "paused"
    assert tasks["T1.1"]["status"] == "NEEDS_HUMAN"
    assert tasks["T2.1"]["status"] == "BLOCKED"
    assert not any(
        event.get("event") == "run_status_changed" and event.get("to") == "needs_human"
        for event in _events(run_dir)
    )
