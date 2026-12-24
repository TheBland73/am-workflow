"""e2e: a fake model (G-33) and the real probe (G-03) drive one ticket end to end."""

from __future__ import annotations
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
import pytest
from se.config import load_config
from se.orchestrator import Orchestrator
from se.probe import ProbeRunner
from se.runtime import FakeCliHarness, FakeProvider

pytestmark = pytest.mark.e2e
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
KEY = "coder/coding/N_code/1"
TICKET: dict[str, Any] = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
    "anchors": {"test_cases": ["TC-01"]},
}
ENVELOPE: dict[str, Any] = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "diff", "ref": "src/app.py", "summary": "created app"}],
    "payload": {"summary": "added app"},
    "self_report": "done",
}


class _RaisingExecutor:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        raise OSError("executor exploded")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def _scenario(tmp_path: Path, probe_exit_code: int = 0) -> tuple[FakeProvider, Path]:
    path = tmp_path / "scenario.json"
    path.write_text(
        json.dumps(
            {
                "responses": {KEY: ENVELOPE},
                "ticket": {"exit_code": 0, "probe_exit_code": probe_exit_code},
            }
        ),
        encoding="utf-8",
    )
    return FakeProvider(path), path  # the fake model loads the same scenario file


def _orchestrator(tmp_path: Path, scenario: Path) -> Orchestrator:
    harness = FakeCliHarness(FIXTURES / "fake_cli.py", scenario)
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=harness,
        probe=ProbeRunner(),
    )


def _write_gate_test_md(run_dir: Path, *, probe_cmd: str | None = None) -> None:
    """Write the ``test.md`` the real probe reads from the run directory.

    The default probe checks an artifact the ticket must have produced in its
    worktree (``src/app.py``, the T1.1 allowed file), never ``state.json``: the
    latter lives in the run directory and would make the gate vacuously true.
    """
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    python = sys.executable
    deploy_cmd = (
        "import pathlib; pathlib.Path('gate-marker.txt').write_text('ran', encoding='utf-8')"
    )
    if probe_cmd is None:
        probe_cmd = (
            "import pathlib, sys; sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)"
        )
    (artifacts / "test.md").write_text(
        "### TC-01\n\n"
        "requirement: REQ-01\n"
        "preconditions: none\n"
        "input: none\n"
        "expected: observable\n"
        f'deploy_cmd: "{python}" -c "{deploy_cmd}"\n'
        f'probe_cmd: "{python}" -c "{probe_cmd}"\n',
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("probe_exit", "ticket_status", "run_status", "task_status", "outcome"),
    [
        (0, "DONE", "running", "DONE", "PASS"),
        (1, "FAILED", "needs_human", "NEEDS_HUMAN", "FAIL_GATE"),
    ],
)
def test_fake_ticket_runs_full_loop(
    tmp_path: Path,
    probe_exit: int,
    ticket_status: str,
    run_status: str,
    task_status: str,
    outcome: str,
) -> None:
    provider, scenario = _scenario(tmp_path, probe_exit)
    orchestrator = _orchestrator(tmp_path, scenario)
    # §4.5 step 5: the gate runs in the ticket's worktree, so the ticket carries
    # one and the coder's artifact (src/app.py) is created there, not in the run
    # directory.
    worktree = tmp_path / "worktree"
    (worktree / "src").mkdir(parents=True)
    if probe_exit == 0:
        (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    run_dir = orchestrator.start("fake ticket", tickets=[dict(TICKET, worktree=str(worktree))])
    _write_gate_test_md(run_dir)
    result = orchestrator.run_once()
    assert result is not None and result["status"] == ticket_status
    # The gate's deploy command must have run inside the worktree, not the run
    # directory; and state.json living in the run directory must not make the
    # gate pass when the worktree artifact is missing.
    assert (worktree / "gate-marker.txt").is_file()
    assert not (run_dir / "gate-marker.txt").exists()
    assert (run_dir / "state.json").is_file()
    assert (
        provider.respond(role="coder", ticket_kind="coding", node_id="N_code", attempt=1)
        == ENVELOPE
    )
    with pytest.raises(KeyError):
        provider.respond(role="coder", ticket_kind="coding", node_id="N_code", attempt=2)
    state = _read_json(run_dir / "state.json")
    assert (state["seq"], state["status"], state["queue"], state["running"]) == (
        4,
        run_status,
        [],
        [],
    )
    assert state["tasks"][0]["status"] == task_status
    assert state["tasks"][0]["attempts"][0]["outcome"] == outcome
    ticket = state["tickets"][0]
    assert ticket["status"] == ("NEEDS_HUMAN" if probe_exit else ticket_status)
    events = _events(run_dir)
    assert [event["event"] for event in events][:6] == [
        "run_started",
        "task_created",
        "ticket_selected",
        "ticket_dispatched",
        "ticket_finished",
        "outcome_derived",
    ]
    assert events[5]["outcome"] == outcome
    # spec-ui §1.1: every line carries the shared envelope and uses ``ticket``.
    for event in events:
        assert event["seq"] >= 1
        assert event["run_id"] == run_dir.name
        assert event["ts"]
        assert "type" not in event and "ticket_id" not in event
    # spec-ui §1.2 #5: dispatch carries the real child pid.
    dispatched = next(event for event in events if event["event"] == "ticket_dispatched")
    assert isinstance(dispatched["pid"], int) and dispatched["pid"] != os.getpid()
    # spec-orchestrator §4.1: attempts record entry node and bounds.
    attempt = state["tasks"][0]["attempts"][0]
    assert attempt["entry_node"] == "N_code"
    assert attempt["started_at"] and attempt["finished_at"]
    if probe_exit == 0:
        assert result["pid"] != os.getpid()  # the executor ran in a child process
        assert state["status"] == "running"  # sealing is out of scope here
        assert ticket["evidence"][0] == ENVELOPE["evidence"][0]
        assert ticket["evidence"][-1]["type"] == "probe"
        child = _read_json(run_dir / "logs" / ticket["id"] / "result.json")
        assert child["pid"] == result["pid"] and child["envelope"] == ENVELOPE
        assert [event["seq"] for event in events] == [2, 2, 3, 3, 4, 4]
    else:
        # T04: a probe failure is an attempt-level FAIL_GATE, never ticket/task completion.
        assert result["error"] == "probe exit 1"
        assert ticket["error"] == "probe exit 1"
        assert ticket["evidence"][-1]["type"] == "probe"
        assert events[4]["event"] == "ticket_finished"
        # T04: the exhausted attempt is quarantined; its final ticket/event status
        # awaits adjudication, while outcome_derived preserves FAIL_GATE.
        assert events[4]["status"] == "NEEDS_HUMAN"
        assert events[4]["error"] == "probe exit 1"
        assert events[4]["exit_code"] == 0
        assert events[-1]["event"] == "run_status_changed"
        assert (events[-1]["from"], events[-1]["to"]) == ("running", "needs_human")
        assert events[-1]["needs_human_count"] == 1


def test_coding_ticket_without_worktree_fails_closed(tmp_path: Path) -> None:
    """A coding gate with no worktree must not fall back to the run directory.

    ``state.json`` lives in the run directory from run start, so the injected
    ``ProbeRunner`` (default cwd = run directory) would pass a state.json probe
    vacuously.  The gate must fail closed instead (spec-orchestrator §4.5 step 5).
    """
    _, scenario = _scenario(tmp_path)
    orchestrator = _orchestrator(tmp_path, scenario)
    run_dir = orchestrator.start("no worktree", tickets=[TICKET])
    state_probe = "import pathlib, sys; sys.exit(0 if pathlib.Path('state.json').is_file() else 1)"
    _write_gate_test_md(run_dir, probe_cmd=state_probe)
    result = orchestrator.run_once()
    assert result is not None
    assert result["status"] == "FAILED"
    assert result["error"] == "probe exit 1"
    state = _read_json(run_dir / "state.json")
    assert state["tasks"][0]["attempts"][0]["outcome"] == "FAIL_GATE"
    # The vacuous-truth source exists, yet no gate command ran in the run dir.
    assert (run_dir / "state.json").is_file()
    assert not (run_dir / "gate-marker.txt").exists()


def test_executor_exception_is_persisted_as_failure(tmp_path: Path) -> None:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_RaisingExecutor(),
        probe=lambda ticket, run_dir: 0,
    )
    run_dir = orchestrator.start("boom", tickets=[TICKET])
    result = orchestrator.run_once()
    assert result is not None and result["status"] == "FAILED"
    assert result["error"] == "OSError: executor exploded"
    state = _read_json(run_dir / "state.json")
    assert (state["seq"], state["status"], state["queue"], state["running"]) == (
        4,
        "needs_human",
        [],
        [],
    )
    assert state["tasks"][0]["status"] == "NEEDS_HUMAN"
    assert state["tasks"][0]["attempts"][0]["outcome"] == "FAIL_CONTRACT"
    ticket = state["tickets"][0]
    assert ticket["status"] == "FAILED"
    assert ticket["error"] == "OSError: executor exploded"
    events = _events(run_dir)
    finished = next(event for event in events if event["event"] == "ticket_finished")
    assert finished["status"] == "FAILED"
    assert finished["error"] == "OSError: executor exploded"
    derived = next(event for event in events if event["event"] == "outcome_derived")
    assert derived["outcome"] == "FAIL_CONTRACT"
    assert events[-1]["event"] == "run_status_changed"


def test_paused_run_stops_dispatch(tmp_path: Path) -> None:
    scenario = tmp_path / "fail.json"
    scenario.write_text(
        json.dumps({"responses": {KEY: ENVELOPE}, "ticket": {"exit_code": 1}}), encoding="utf-8"
    )
    tickets = [
        dict(TICKET, id=f"T{index}.1-a1-N_code", task_id=f"T{index}.1") for index in (1, 2, 3)
    ]
    orchestrator = _orchestrator(tmp_path, scenario)
    run_dir = orchestrator.start("pause", tickets=tickets)
    assert orchestrator.run_once()["status"] == "FAILED"
    assert orchestrator.run_once()["status"] == "FAILED"
    assert _read_json(run_dir / "state.json")["status"] == "paused"
    assert orchestrator.run_once() is None
    assert _read_json(run_dir / "state.json")["tickets"][2]["status"] == "QUEUED"


def test_real_probe_executes_commands_and_judges_exit_codes(tmp_path: Path) -> None:
    """G-03: the gate launches real subprocesses; their exit codes are the verdict."""
    run_dir = tmp_path / "run"
    (run_dir / "artifacts").mkdir(parents=True)
    python = sys.executable
    marker = "probe-marker.txt"
    deploy_code = f"import pathlib; pathlib.Path('{marker}').write_text('ran', encoding='utf-8')"
    probe_code = f"import pathlib, sys; sys.exit(0 if pathlib.Path('{marker}').is_file() else 1)"
    (run_dir / "artifacts" / "test.md").write_text(
        "### TC-01\n\n"
        "requirement: REQ-01\n"
        "preconditions: none\n"
        "input: none\n"
        "expected: marker exists\n"
        f'deploy_cmd: "{python}" -c "{deploy_code}"\n'
        f'probe_cmd: "{python}" -c "{probe_code}"\n'
        "\n### TC-02\n\n"
        "requirement: REQ-02\n"
        "preconditions: none\n"
        "input: none\n"
        "expected: fail\n"
        f'deploy_cmd: "{python}" -c "raise SystemExit(0)"\n'
        f'probe_cmd: "{python}" -c "raise SystemExit(7)"\n',
        encoding="utf-8",
    )
    runner = ProbeRunner()
    passing = {"id": TICKET["id"], "anchors": {"test_cases": ["TC-01"]}}
    assert runner.run(passing, run_dir) == 0
    assert (run_dir / marker).read_text(encoding="utf-8") == "ran"
    failing = {"id": TICKET["id"], "anchors": {"test_cases": ["TC-02"]}}
    assert runner.run(failing, run_dir) == 7


def test_harness_kills_child_on_timeout(tmp_path: Path) -> None:
    scenario = tmp_path / "sleep.json"
    scenario.write_text(
        json.dumps({"responses": {KEY: ENVELOPE}, "ticket": {"exit_code": 0, "sleep_s": 30}}),
        encoding="utf-8",
    )
    harness = FakeCliHarness(FIXTURES / "fake_cli.py", scenario, timeout_s=0.2)
    outcome = harness.run(TICKET, tmp_path / "run")
    assert outcome["timed_out"] is True
    assert outcome["timeout_s"] == 0.2
    assert outcome["returncode"] != 0
