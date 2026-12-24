"""Independent black-box acceptance for T04 (D-098).

Written by t04-acceptor, not by the T04 implementer.  The scenarios drive the
real root `se.run` entry or the public Orchestrator with a real child CLI
executor and the real probe runner.  They read only persisted state, events,
manifests, child-call logs and the resulting repository.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import se  # noqa: E402
from se.config import load_config  # noqa: E402
from se.orchestrator import Orchestrator, Sealer  # noqa: E402
from se.probe import ProbeRunner  # noqa: E402
from se.runtime import CliAgentExecutor, PlanningExecutor  # noqa: E402

HARNESS_SOURCE = """import json
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
PLAN = json.loads((BASE / "plan.json").read_text(encoding="utf-8"))
REQUEST = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
TICKET = REQUEST["ticket"]
TASK_ID = str(TICKET["task_id"])
ATTEMPT = int(TICKET["attempt_no"])
RULE = PLAN.get("task_artifact", {}).get(TASK_ID, PLAN.get("default_artifact", True))
if isinstance(RULE, dict):
    if "flag" in RULE:
        WRITE = Path(RULE["flag"]).is_file()
    else:
        WRITE = ATTEMPT in RULE.get("attempts", [])
else:
    WRITE = bool(RULE)
with Path(PLAN["log"]).open("a", encoding="utf-8") as handle:
    handle.write(json.dumps({
        "task_id": TASK_ID,
        "attempt": ATTEMPT,
        "ticket": TICKET["id"],
        "pid": os.getpid(),
        "cwd": os.getcwd(),
        "wrote": WRITE,
    }, ensure_ascii=False) + "\\n")
if WRITE:
    target = Path("src/app.py")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        f"VALUE = {TASK_ID!r} ATTEMPT = {ATTEMPT!r}\\n", encoding="utf-8"
    )
result_path = Path(REQUEST["result_path"])
result_path.parent.mkdir(parents=True, exist_ok=True)
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "harness claimed"}],
    "payload": {},
    "self_report": f"independent t04 harness wrote={WRITE}",
}
result_path.write_text(
    json.dumps(
        {"ticket": TICKET, "pid": os.getpid(), "envelope": envelope},
        ensure_ascii=False,
    ) + "\\n",
    encoding="utf-8",
)
raise SystemExit(0)
"""

TASK_LINE = (
    "- [ ] {id} 测试任务 <!-- id: {id}; kind: coding; deps: {deps}; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->\n"
)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _harness(work: Path, plan: Mapping[str, Any]) -> tuple[Path, Path]:
    work.mkdir(parents=True, exist_ok=True)
    harness_dir = work / "harness"
    harness_dir.mkdir(exist_ok=True)
    script = harness_dir / "independent_harness.py"
    script.write_text(HARNESS_SOURCE, encoding="utf-8")
    log = work / "harness-calls.ndjson"
    full_plan = dict(plan)
    full_plan["log"] = str(log)
    (harness_dir / "plan.json").write_text(
        json.dumps(full_plan, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return script, log


def _config_text(script: Path) -> str:
    return "\n".join(
        [
            "[model]",
            'name = "claude-haiku-5-5"',
            "[harness]",
            'default = "claude"',
            f"claude_bin = {json.dumps(sys.executable)}",
            f"claude_args = [{json.dumps(str(script))}]",
            "",
        ]
    )


def _calls(log: Path) -> list[dict[str, Any]]:
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def _task(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    task = next((item for item in state["tasks"] if item["id"] == task_id), None)
    assert task is not None, f"missing task {task_id}"
    return task


def _coder_tickets(state: Mapping[str, Any], task_id: str) -> list[dict[str, Any]]:
    tickets = [
        item
        for item in state["tickets"]
        if item["task_id"] == task_id and item.get("role") in {"coder", "fixer"}
    ]
    return sorted(tickets, key=lambda item: item["attempt_no"])


def _no_dangling(state: Mapping[str, Any]) -> None:
    assert state.get("running") == [], state.get("running")
    assert state.get("queue") == [], state.get("queue")
    assert all(item["status"] != "RUNNING" for item in state["tasks"])
    assert all(item["status"] not in {"RUNNING", "QUEUED"} for item in state["tickets"])


def _ordered_events(events: list[dict[str, Any]]) -> None:
    seqs = [item["seq"] for item in events]
    assert all(isinstance(seq, int) for seq in seqs)
    assert seqs == sorted(seqs)


def _ok(name: str, started: float, detail: str) -> None:
    print(f"OK {name} ({time.monotonic() - started:.2f}s): {detail}", flush=True)


def _scenario_cli_success(work: Path) -> None:
    started = time.monotonic()
    script, log = _harness(work, {"default_artifact": True})
    project = work / "project"
    project.mkdir(parents=True)
    (project / "se.toml").write_text(_config_text(script), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), env.get("PYTHONPATH")) if part
    )
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, "-m", "se", "run", "--idea", "T04 independent success"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    run_id = completed.stdout.strip()
    assert run_id and "\n" not in run_id, completed.stdout
    run_dir = project / "runs" / run_id
    state = _json(run_dir / "state.json")
    manifest = _json(run_dir / "manifest.json")
    events = _events(run_dir)
    _ordered_events(events)
    assert state["status"] == "completed"
    assert all(item["status"] == "DONE" for item in state["tasks"])
    assert state["evaluation"]["status"] == "accepted"
    _no_dangling(state)
    assert manifest["sealed_at"], manifest
    completed_events = [item for item in events if item["event"] == "run_completed"]
    assert len(completed_events) == 1 and completed_events[0]["sealed"] is True
    assert events[-1]["event"] == "run_completed"
    assert [item["to"] for item in events if item["event"] == "run_status_changed"][-1] == (
        "completed"
    )
    task = _task(state, "T1.1")
    assert task["status"] == "DONE" and task["attempt"] == 1
    assert [item["outcome"] for item in task["attempts"]] == ["PASS"]
    coder = _coder_tickets(state, "T1.1")
    assert len(coder) == 1 and coder[0]["status"] == "DONE"
    finished = next(
        item
        for item in events
        if item["event"] == "ticket_finished" and item["ticket"] == coder[0]["id"]
    )
    assert finished["status"] == "DONE" and finished["exit_code"] == 0
    assert "error" not in finished
    calls = _calls(log)
    assert [item["task_id"] for item in calls] == ["T1.1"]
    assert calls[0]["pid"] != os.getpid() and calls[0]["wrote"] is True
    assert (run_dir / "project" / "src" / "app.py").is_file()
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    entries = [
        json.loads(line) for line in changelog.read_text(encoding="utf-8").splitlines() if line
    ]
    assert [entry["status"] for entry in entries] == ["SUCCESS"]
    _ok(
        "scenario_cli_success",
        started,
        f"run={run_id} tasks=DONE evaluation=accepted sealed=True child_pid={calls[0]['pid']}",
    )


def _scenario_gate_failure(work: Path, tmp: Path) -> Path:
    started = time.monotonic()
    script, log = _harness(work, {"default_artifact": False})
    config_path = work / "se.toml"
    config_path.write_text(_config_text(script), encoding="utf-8")
    run_dir = se.run(
        "T04 independent gate failure",
        config=load_config(config_path),
        runs_dir=work / "runs",
    )
    state = _json(run_dir / "state.json")
    manifest = _json(run_dir / "manifest.json")
    events = _events(run_dir)
    _ordered_events(events)
    assert state["status"] == "needs_human"
    assert manifest["sealed_at"] is None
    assert not any(item["event"] == "run_completed" for item in events)
    _no_dangling(state)
    task = _task(state, "T1.1")
    assert task["status"] == "NEEDS_HUMAN" and task["attempt"] == 3
    assert [item["outcome"] for item in task["attempts"]] == ["FAIL_GATE"] * 3
    assert all(item["outcome"] != "PASS" for item in task["attempts"])
    tickets = _coder_tickets(state, "T1.1")
    assert [item["attempt_no"] for item in tickets] == [1, 2, 3]
    assert [item["status"] for item in tickets] == [
        "FAILED",
        "FAILED",
        "NEEDS_HUMAN",
    ], [(item["id"], item["role"], item["status"]) for item in state["tickets"]]
    assert all(item["error"] == "probe exit 1" for item in tickets)
    assert not any(item.get("role") == "reviewer" for item in state["tickets"])
    finished = [
        item
        for item in events
        if item["event"] == "ticket_finished"
        and item["ticket"] in {ticket["id"] for ticket in tickets}
    ]
    assert [item["attempt"] for item in finished] == [1, 2, 3]
    assert [item["status"] for item in finished] == ["FAILED", "FAILED", "NEEDS_HUMAN"]
    assert [item["exit_code"] for item in finished] == [0, 0, 0]
    assert [item["error"] for item in finished] == ["probe exit 1"] * 3
    derived = [
        item
        for item in events
        if item["event"] == "outcome_derived"
        and item["ticket"] in {ticket["id"] for ticket in tickets}
    ]
    assert [item["outcome"] for item in derived] == ["FAIL_GATE"] * 3
    assert [item["reason"] for item in derived] == ["probe exit 1"] * 3
    retries = [item for item in events if item["event"] == "retry_scheduled"]
    assert [item["attempt"] for item in retries] == [2, 3]
    assert [item["reason"] for item in retries] == ["probe exit 1", "probe exit 1"]
    assert [item["retry_limit"] for item in retries] == [3, 3]
    status_events = [item for item in events if item["event"] == "run_status_changed"]
    assert status_events[-1]["to"] == "needs_human"
    assert isinstance(status_events[-1]["reason"], str) and status_events[-1]["reason"]
    calls = _calls(log)
    assert [(item["task_id"], item["attempt"], item["wrote"]) for item in calls] == [
        ("T1.1", 1, False),
        ("T1.1", 2, False),
        ("T1.1", 3, False),
    ]
    assert all(item["pid"] != os.getpid() for item in calls)
    _ok(
        "scenario_gate_failure_exit0",
        started,
        "exit_code=[0,0,0] outcome=[FAIL_GATE,FAIL_GATE,FAIL_GATE] "
        "ticket=[FAILED,FAILED,NEEDS_HUMAN] error='probe exit 1' sealed=None",
    )
    return run_dir


class _TaskPlanner(PlanningExecutor):
    body = ""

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
        head, _, _ = payload["document"].partition("## Phase")
        payload["document"] = head + self.body
        result["payload"] = payload
        return dict(outcome, result=result)


class _DependencyPlanner(_TaskPlanner):
    body = (
        "## Phase 1\n\n"
        + TASK_LINE.format(id="T2.1", deps="T1.1")
        + TASK_LINE.format(id="T1.1", deps="-")
        + TASK_LINE.format(id="T3.1", deps="-")
    )


def _wait_state(
    run_dir: Path,
    predicate: Callable[[dict[str, Any]], Any],
    timeout: float = 45.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            state = _json(run_dir / "state.json")
        except (OSError, ValueError):
            state = None
        if isinstance(state, dict) and predicate(state):
            return state
        time.sleep(0.03)
    raise AssertionError(f"timed out waiting for state in {run_dir}")


def _place(control: Path, name: str, payload: Mapping[str, Any]) -> None:
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, control / name)


def _orchestrator(
    work: Path,
    script: Path,
    direct: PlanningExecutor,
) -> Orchestrator:
    config_path = work / "se.toml"
    config_path.write_text(_config_text(script), encoding="utf-8")
    return Orchestrator(
        work / "runs",
        config=load_config(config_path),
        executor=CliAgentExecutor([sys.executable, str(script)], timeout_s=60.0),
        direct_executor=direct,
        doc_verify=PlanningExecutor.verify,
        probe=ProbeRunner(timeout_s=30.0),
    )


def _scenario_dependency_block_and_recovery(work: Path) -> None:
    started = time.monotonic()
    flag = work / "upstream-fixed.flag"
    script, log = _harness(
        work,
        {
            "default_artifact": True,
            "task_artifact": {"T1.1": {"flag": str(flag)}},
        },
    )
    orchestrator = _orchestrator(work, script, _DependencyPlanner())
    outcome: dict[str, Any] = {}

    def drive() -> None:
        try:
            outcome["run_dir"] = orchestrator.run_to_completion(
                "T04 independent dependency recovery", wait_for_control=True
            )
        except BaseException as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=drive, daemon=True)
    worker.start()
    run_dir: Path | None = None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and run_dir is None:
        runs = work / "runs"
        if runs.is_dir():
            dirs = sorted(item for item in runs.iterdir() if (item / "state.json").is_file())
            if dirs:
                run_dir = dirs[0]
        time.sleep(0.03)
    assert run_dir is not None, "resident run directory was not created"
    try:

        def blocked_ready(state: dict[str, Any]) -> bool:
            tasks = {item.get("id"): item for item in state.get("tasks") or []}
            t1 = tasks.get("T1.1") or {}
            t2 = tasks.get("T2.1") or {}
            t3 = tasks.get("T3.1") or {}
            return (
                state.get("status") == "needs_human"
                and t1.get("status") == "NEEDS_HUMAN"
                and len(t1.get("attempts") or []) == 3
                and t3.get("status") == "DONE"
                and t2.get("status") == "BLOCKED"
            )

        blocked_state = _wait_state(run_dir, blocked_ready)
        manifest_blocked = _json(run_dir / "manifest.json")
        assert manifest_blocked["sealed_at"] is None
        _no_dangling(blocked_state)
        upstream = _task(blocked_state, "T1.1")
        downstream = _task(blocked_state, "T2.1")
        independent = _task(blocked_state, "T3.1")
        assert [item["outcome"] for item in upstream["attempts"]] == ["FAIL_GATE"] * 3
        assert downstream["attempt"] == 0 and downstream["attempts"] == []
        assert not _coder_tickets(blocked_state, "T2.1")
        assert independent["attempt"] == 1
        assert [item["outcome"] for item in independent["attempts"]] == ["PASS"]
        assert not any(
            item["event"] == "ticket_dispatched" and item.get("task_id") == "T2.1"
            for item in _events(run_dir)
        )
        calls_blocked = _calls(log)
        assert [(item["task_id"], item["attempt"]) for item in calls_blocked] == [
            ("T1.1", 1),
            ("T1.1", 2),
            ("T1.1", 3),
            ("T3.1", 1),
        ]
        assert [item["wrote"] for item in calls_blocked] == [False, False, False, True]
        assert all(item["pid"] != os.getpid() for item in calls_blocked)

        flag.write_text("independent gate repair\n", encoding="utf-8")
        reason = "verify T04: upstream repaired, regate before unlocking T2.1"
        _place(
            run_dir / "control",
            "0001-retry.json",
            {"type": "adjudicate", "task_id": "T1.1", "decision": "retry", "reason": reason},
        )
        worker.join(timeout=90)
        assert not worker.is_alive(), "resident run did not finish after repair"
        assert "error" not in outcome, outcome.get("error")
        assert outcome["run_dir"] == run_dir

        state = _json(run_dir / "state.json")
        manifest = _json(run_dir / "manifest.json")
        events = _events(run_dir)
        _ordered_events(events)
        assert state["status"] == "completed" and manifest["sealed_at"]
        assert all(item["status"] == "DONE" for item in state["tasks"])
        _no_dangling(state)
        upstream = _task(state, "T1.1")
        assert [item["attempt_no"] for item in upstream["attempts"]] == [1, 2, 3, 4]
        assert [item["outcome"] for item in upstream["attempts"]] == [
            "FAIL_GATE",
            "FAIL_GATE",
            "FAIL_GATE",
            "PASS",
        ]
        upstream_tickets = _coder_tickets(state, "T1.1")
        assert [item["status"] for item in upstream_tickets] == [
            "FAILED",
            "FAILED",
            "FAILED",
            "DONE",
        ]
        downstream = _task(state, "T2.1")
        assert downstream["attempt"] == 1
        assert [item["outcome"] for item in downstream["attempts"]] == ["PASS"]
        assert [item["status"] for item in _coder_tickets(state, "T2.1")] == ["DONE"]
        assert not (run_dir / "quarantine" / "T1.1").exists()
        completed_events = [item for item in events if item["event"] == "run_completed"]
        assert len(completed_events) == 1 and completed_events[0]["sealed"] is True
        calls = _calls(log)
        assert [(item["task_id"], item["attempt"], item["wrote"]) for item in calls] == [
            ("T1.1", 1, False),
            ("T1.1", 2, False),
            ("T1.1", 3, False),
            ("T3.1", 1, True),
            ("T1.1", 4, True),
            ("T2.1", 1, True),
        ]
        first_downstream = next(
            index for index, item in enumerate(calls) if item["task_id"] == "T2.1"
        )
        upstream_pass = next(
            index
            for index, item in enumerate(calls)
            if item["task_id"] == "T1.1" and item["attempt"] == 4
        )
        assert upstream_pass < first_downstream
        ok_pass_seq = next(
            item["seq"]
            for item in events
            if item["event"] == "outcome_derived"
            and item["task_id"] == "T1.1"
            and item["attempt"] == 4
            and item["outcome"] == "PASS"
        )
        dispatch_seq = next(
            item["seq"]
            for item in events
            if item["event"] == "ticket_dispatched" and item.get("task_id") == "T2.1"
        )
        assert ok_pass_seq < dispatch_seq
        _ok(
            "scenario_dependency_block_and_recovery",
            started,
            "blocked_phase: T1.1=NEEDS_HUMAN T2.1=BLOCKED attempts=0 T3.1=DONE sealed=None; "
            f"recovered: T1.1 outcomes={[item['outcome'] for item in _task(state, 'T1.1')['attempts']]} "
            f"T2.1 attempts={downstream['attempt']} outcome=PASS sealed=True pass_seq={ok_pass_seq} "
            f"dispatch_seq={dispatch_seq}",
        )
    finally:
        worker.join(timeout=1)


class _ReviewPlanner(PlanningExecutor):
    def __init__(self, responses: list[Mapping[str, Any]]) -> None:
        self._responses = list(responses)
        self.review_tickets: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("role") != "reviewer":
            return super().run(ticket, run_dir, on_start=on_start)
        self.review_tickets.append(dict(ticket))
        return self._responses.pop(0)


def _review_reply(verdict: str) -> Mapping[str, Any]:
    status = "PASSED" if verdict == "PASSED" else "FAILED"
    return {
        "returncode": 0,
        "pid": None,
        "result": {
            "files_modified": [],
            "evidence": [{"type": "log", "ref": "src/app.py", "summary": verdict}],
            "payload": {
                "verdict": verdict,
                "rubric": [
                    {
                        "item": "implementation follows design and allowed files",
                        "status": status,
                        "evidence": "src/app.py:1",
                    }
                ],
            },
            "self_report": "independent T04 review fixture",
        },
    }


def _scenario_retry_does_not_inherit_pass(work: Path) -> None:
    started = time.monotonic()
    script, log = _harness(
        work, {"default_artifact": True, "task_artifact": {"T1.1": {"attempts": [1]}}}
    )
    planner = _ReviewPlanner(
        [
            _review_reply("NOT_CONFIRMED"),
            _review_reply("PASSED"),
            _review_reply("PASSED"),
        ]
    )
    orchestrator = _orchestrator(work, script, planner)
    run_dir = orchestrator.run_to_completion("T04 independent retry regate")
    state = _json(run_dir / "state.json")
    manifest = _json(run_dir / "manifest.json")
    events = _events(run_dir)
    _ordered_events(events)
    assert state["status"] == "needs_human"
    assert manifest["sealed_at"] is None
    assert not any(item["event"] == "run_completed" for item in events)
    _no_dangling(state)
    task = _task(state, "T1.1")
    assert task["status"] == "NEEDS_HUMAN" and task["attempt"] == 3
    assert [item["attempt_no"] for item in task["attempts"]] == [1, 2, 3]
    assert [item["outcome"] for item in task["attempts"]] == [
        "FAIL_REVIEW",
        "FAIL_GATE",
        "FAIL_GATE",
    ]
    assert all(item["outcome"] != "PASS" for item in task["attempts"])
    tickets = _coder_tickets(state, "T1.1")
    assert [item["status"] for item in tickets] == ["DONE", "FAILED", "NEEDS_HUMAN"]
    reviewers = [item for item in state["tickets"] if item.get("role") == "reviewer"]
    assert len(reviewers) == 1 and len(planner.review_tickets) == 1
    assert reviewers[0]["attempt_no"] == 1 and reviewers[0]["verdict"] == "NOT_CONFIRMED"
    calls = _calls(log)
    assert [(item["attempt"], item["wrote"]) for item in calls] == [
        (1, True),
        (2, False),
        (3, False),
    ]
    assert len({item["pid"] for item in calls}) == 3
    assert all(item["pid"] != os.getpid() for item in calls)
    coder_finished = [
        item
        for item in events
        if item["event"] == "ticket_finished"
        and item["ticket"] in {ticket["id"] for ticket in tickets}
    ]
    assert [item["attempt"] for item in coder_finished] == [1, 2, 3]
    assert [item["status"] for item in coder_finished] == ["DONE", "FAILED", "NEEDS_HUMAN"]
    assert [item["exit_code"] for item in coder_finished] == [0, 0, 0]
    assert [item.get("error") for item in coder_finished] == [
        None,
        "probe exit 1",
        "probe exit 1",
    ]
    derived = [
        item for item in events if item["event"] == "outcome_derived" and item["task_id"] == "T1.1"
    ]
    assert [item["outcome"] for item in derived] == ["FAIL_REVIEW", "FAIL_GATE", "FAIL_GATE"]
    assert all(item["outcome"] != "PASS" for item in derived)
    _ok(
        "scenario_retry_does_not_inherit_old_pass",
        started,
        "a1 gate PASS then review NOT_CONFIRMED => FAIL_REVIEW; "
        "a2/a3 child exit0 without artifact => FAIL_GATE; outcomes="
        f"{[item['outcome'] for item in task['attempts']]} attempts=[1,2,3] "
        f"child_pids={[item['pid'] for item in calls]} sealed=None",
    )


def _scenario_sealer_rejects_dangling_state(source_run: Path, work: Path) -> None:
    started = time.monotonic()
    tampered = work / "tampered-run"
    shutil.copytree(source_run, tampered)
    state = _json(tampered / "state.json")
    state["status"] = "completed"
    for task in state["tasks"]:
        task["status"] = "DONE"
    for ticket in state["tickets"]:
        ticket["status"] = "DONE"
    state["queue"] = []
    state["running"] = ["ghost-child"]
    (tampered / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        Sealer(tampered).seal()
    except ValueError as error:
        message = str(error)
    else:
        raise AssertionError("Sealer accepted completed state with dangling running entry")
    assert "悬空 running" in message, message
    manifest = _json(tampered / "manifest.json")
    assert manifest["sealed_at"] is None, manifest
    _ok("scenario_sealer_guard", started, f"ValueError={message!r} sealed_at=None")


def main() -> int:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="t04-independent-verify-") as raw:
        tmp = Path(raw)
        _scenario_cli_success(tmp / "success")
        gate_run = _scenario_gate_failure(tmp / "gate-failure", tmp)
        _scenario_dependency_block_and_recovery(tmp / "dependency")
        _scenario_retry_does_not_inherit_pass(tmp / "retry-pass")
        _scenario_sealer_rejects_dangling_state(gate_run, tmp / "seal-guard")
    print("T04_INDEPENDENT_VERIFY_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
