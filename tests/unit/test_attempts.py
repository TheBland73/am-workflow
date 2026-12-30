"""Unit: rework attempt loop, clean re-cut and circuit breaker (D-052 / D-053).

Tests import only package-root public entries. The VCS port is replaced with a
filesystem-only double here; ``tools/verify/ticket_14b.py`` covers the real
``CliGit`` re-cut with a real subprocess.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor
from se.usage import load_usage

pytestmark = pytest.mark.unit

TASK_LINE = (
    "- [ ] {id} 测试任务 <!-- id: {id}; kind: coding; deps: {deps}; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->\n"
)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _config(tmp_path: Path) -> Any:
    return load_config(tmp_path / "missing.toml")


class _FakeGit:
    """Filesystem-only worktree port: every cut starts from an empty directory."""

    def __init__(self) -> None:
        self.cuts: list[Path] = []
        self.removals: list[Path] = []
        self.quarantines: list[tuple[Path, Path, str]] = []

    def ensure_repo(self) -> None:
        pass

    def add_worktree(self, path: str | Path) -> Path:
        worktree = Path(path)
        self.cuts.append(worktree)
        if worktree.exists():
            shutil.rmtree(worktree)
        worktree.mkdir(parents=True)
        return worktree

    def remove_worktree(self, path: str | Path) -> None:
        self.removals.append(Path(path))
        shutil.rmtree(path, ignore_errors=True)

    def quarantine_worktree(
        self, worktree: str | Path, quarantine_root: str | Path, task_id: str
    ) -> Path:
        """B11: the attempt loop must reach the VCS port instead of copying itself."""
        source = Path(worktree)
        destination = Path(quarantine_root) / task_id
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.quarantines.append((source, Path(quarantine_root), task_id))
        shutil.move(str(source), str(destination))
        return destination

    def diff_names(self, worktree: str | Path) -> list[str]:
        del worktree
        return []


class _BrokenDiffGit(_FakeGit):
    """The worktree is cut, but the diff command fails (infrastructure error)."""

    def diff_names(self, worktree: str | Path) -> list[str]:
        del worktree
        raise OSError("git diff failed")


class _LeakExecutor:
    """Fails every attempt; ``leak.txt`` exposes a worktree reused across attempts."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        if (worktree / "leak.txt").exists():
            return {"returncode": 99, "result": None}
        (worktree / "leak.txt").write_text(str(ticket["attempt_no"]), encoding="utf-8")
        return {"returncode": 1, "result": None}


class _DriftExecutor:
    """Returns a contract-valid result but writes a file outside ``allowed_files``."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        (worktree / "evil.py").write_text("unauthorized\n", encoding="utf-8")
        return {
            "returncode": 0,
            "result": {
                "files_modified": ["evil.py"],
                "evidence": [{"type": "diff", "ref": "evil.py"}],
                "payload": {},
                "self_report": "done",
            },
        }


class _NestedDriftExecutor:
    """Writes only a nested file, to prove ``src/*.py`` does not cross ``/``."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src" / "vendor").mkdir(parents=True)
        (worktree / "src" / "vendor" / "evil.py").write_text("unauthorized\n", encoding="utf-8")
        return {
            "returncode": 0,
            "result": {
                "files_modified": ["src/vendor/evil.py"],
                "evidence": [{"type": "diff", "ref": "src/vendor/evil.py"}],
                "payload": {},
                "self_report": "done",
            },
        }


class _TaskMdPlanner(PlanningExecutor):
    """``PlanningExecutor`` whose ``task.md`` body is replaced by a fixture."""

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


class _CyclicPlanner(_TaskMdPlanner):
    body = (
        "## Phase 1\n\n"
        + TASK_LINE.format(id="T1.1", deps="T2.1")
        + "\n## Phase 2\n\n"
        + TASK_LINE.format(id="T2.1", deps="T1.1")
    )


class _BadIdPlanner(_TaskMdPlanner):
    body = "## Phase 1\n\n" + TASK_LINE.format(id="1bad", deps="-")


class _ConflictIdPlanner(_TaskMdPlanner):
    """A coding task id that collides with a planning task id (B1)."""

    body = "## Phase 1\n\n" + TASK_LINE.format(id="P-DESIGN", deps="-")


class _DependentFirstPlanner(_TaskMdPlanner):
    body = (
        "## Phase 1\n\n"
        + TASK_LINE.format(id="T1.2", deps="T1.1")
        + TASK_LINE.format(id="T1.1", deps="-")
    )


class _ThreeIndependentPlanner(_TaskMdPlanner):
    body = (
        "## Phase 1\n\n"
        + TASK_LINE.format(id="T1.1", deps="-")
        + "\n## Phase 2\n\n"
        + TASK_LINE.format(id="T2.1", deps="-")
        + "\n## Phase 3\n\n"
        + TASK_LINE.format(id="T3.1", deps="-")
    )


class _GlobPlanner(_TaskMdPlanner):
    """``allowed-files: src/*.py`` (must not admit nested directories)."""

    body = "## Phase 1\n\n" + TASK_LINE.format(id="T1.1", deps="-").replace(
        "allowed-files: src/app.py", "allowed-files: src/*.py"
    )


def _orchestrator(
    tmp_path: Path,
    *,
    planner: PlanningExecutor | None = None,
    executor: Any = None,
    git: Any = None,
    real_git: bool = False,
) -> Orchestrator:
    kwargs: dict[str, Any] = {}
    if not real_git:
        kwargs["git"] = git if git is not None else _FakeGit()
    return Orchestrator(
        tmp_path / "runs",
        config=_config(tmp_path),
        executor=executor,
        direct_executor=planner if planner is not None else PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
        **kwargs,
    )


def _assert_config_error(orchestrator: Orchestrator, idea: str) -> None:
    """The config error type stays internal; assert it by its D-058 name."""
    with pytest.raises(RuntimeError) as raised:
        orchestrator.run_to_completion(idea)
    assert type(raised.value).__name__ == "DispatchConfigError", raised.value


def test_retry_limit_exhausts_after_three_clean_attempts(tmp_path: Path) -> None:
    """D-052 / D-053: three attempts, each from a fresh worktree, then NEEDS_HUMAN."""
    git = _FakeGit()
    orchestrator = _orchestrator(tmp_path, executor=_LeakExecutor(), git=git)

    run_dir = orchestrator.run_to_completion("rework")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["attempt"] == 3
    assert len(task["attempts"]) == 3
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT"] * 3
    assert task["status"] == "NEEDS_HUMAN"
    assert state["status"] == "needs_human"
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is None
    # D-016: one worktree per ticket; each attempt got its own fresh cut and
    # the two failed worktrees were discarded before the next attempt.
    assert [path.name for path in git.cuts] == [
        "T1.1-a1-N_code",
        "T1.1-a2-N_fix",
        "T1.1-a3-N_fix",
    ], git.cuts
    assert len(git.removals) == 2, git.removals
    assert all(isinstance(ticket["id"], str) for ticket in state["tickets"])

    codes = [
        event.get("exit_code")
        for event in _events(run_dir)
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    # 99 means attempt 2 saw attempt 1's leak; 1 means every cut was clean.
    assert codes == [1, 1, 1], codes


def test_exhausted_ticket_event_matches_final_ticket_status(tmp_path: Path) -> None:
    """T04: the final attempt is awaiting adjudication in both state and events."""
    orchestrator = _orchestrator(tmp_path, executor=_LeakExecutor(), git=_FakeGit())

    run_dir = orchestrator.run_to_completion("rework")

    state = _read_json(run_dir / "state.json")
    tickets = [ticket for ticket in state["tickets"] if ticket["task_id"] == "T1.1"]
    assert tickets[-1]["id"] == "T1.1-a3-N_fix"
    assert tickets[-1]["status"] == "NEEDS_HUMAN"
    assert [ticket["status"] for ticket in tickets[:-1]] == ["FAILED", "FAILED"]
    finished = {
        event["ticket"]: event for event in _events(run_dir) if event["event"] == "ticket_finished"
    }
    assert [finished[ticket["id"]]["status"] for ticket in tickets] == [
        ticket["status"] for ticket in tickets
    ]
    derived = [
        event
        for event in _events(run_dir)
        if event["event"] == "outcome_derived" and event["task_id"] == "T1.1"
    ]
    assert [event["outcome"] for event in derived] == ["FAIL_CONTRACT"] * 3
    assert derived[-1]["ticket"] == tickets[-1]["id"]
    assert derived[-1]["outcome"] != "PASS"


def test_drift_outside_allowed_files_fails_every_attempt(tmp_path: Path) -> None:
    """B5 / D-017: real ``CliGit.diff_names`` drives FAIL_DRIFT on every attempt."""
    orchestrator = _orchestrator(tmp_path, executor=_DriftExecutor(), real_git=True)

    run_dir = orchestrator.run_to_completion("drift")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["attempt"] == 3
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_DRIFT"] * 3
    assert task["status"] == "NEEDS_HUMAN"
    tickets = [ticket for ticket in state["tickets"] if ticket["task_id"] == "T1.1"]
    # §4.1: only the ticket owning the quarantined worktree is NEEDS_HUMAN; the
    # discarded earlier attempts keep the failure that diagnosed them.
    assert [ticket["status"] for ticket in tickets] == [
        "FAILED_DRIFT",
        "FAILED_DRIFT",
        "NEEDS_HUMAN",
    ], tickets


def test_glob_does_not_cross_directory_boundaries(tmp_path: Path) -> None:
    """``allowed-files: src/*.py`` must reject ``src/vendor/evil.py`` (D-017)."""
    orchestrator = _orchestrator(
        tmp_path, planner=_GlobPlanner(), executor=_NestedDriftExecutor(), real_git=True
    )

    run_dir = orchestrator.run_to_completion("nested drift")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_DRIFT"] * 3


def test_git_failure_during_drift_does_not_leave_a_running_ticket(tmp_path: Path) -> None:
    """A git error is infrastructure: fail the run, never leave RUNNING behind."""
    orchestrator = _orchestrator(tmp_path, executor=_DriftExecutor(), git=_BrokenDiffGit())

    with pytest.raises(OSError, match="git diff failed"):
        orchestrator.run_to_completion("broken diff")

    run_dir = next((tmp_path / "runs").iterdir())
    state = _read_json(run_dir / "state.json")
    assert state["status"] == "failed"
    assert state["running"] == []
    assert all(ticket["status"] != "RUNNING" for ticket in state["tickets"])
    assert all(task["status"] != "RUNNING" for task in state["tasks"])
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is not None
    # #157: the coding execution actually ran before the git error — it must
    # still have exactly one usage record (QA B1 regression).
    records = load_usage(run_dir)
    assert len(records) == len(state["tickets"]) == 14
    coding = [record for record in records if record["kind"] == "coding"]
    assert len(coding) == 1
    assert coding[0]["status"] == "unavailable"
    assert coding[0]["error_code"] is None  # git infra error is not an execution error


def test_task_specific_retry_limit_is_used(tmp_path: Path) -> None:
    """``retry-limit`` from task.md wins over ``run.attempt_limit``."""

    class _ShortBudgetPlanner(_TaskMdPlanner):
        body = "## Phase 1\n\n" + TASK_LINE.format(id="T1.1", deps="-").replace(
            "retry-limit: 3", "retry-limit: 2"
        )

    orchestrator = _orchestrator(tmp_path, planner=_ShortBudgetPlanner(), executor=_LeakExecutor())

    run_dir = orchestrator.run_to_completion("short budget")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["retry_limit"] == 2
    assert task["attempt"] == 2
    assert len(task["attempts"]) == 2


def test_cyclic_task_deps_are_a_config_error_without_attempts(tmp_path: Path) -> None:
    """B4 / D-058: a dependency cycle is a config error, not three paid attempts."""
    orchestrator = _orchestrator(tmp_path, planner=_CyclicPlanner(), executor=_LeakExecutor())

    _assert_config_error(orchestrator, "cycle")

    run_dir = next((tmp_path / "runs").iterdir())
    state = _read_json(run_dir / "state.json")
    coding = [task for task in state["tasks"] if task["kind"] == "coding"]
    assert {task["id"] for task in coding} == {"T1.1", "T2.1"}
    assert all(task["attempt"] == 0 and task["attempts"] == [] for task in coding)
    assert all(ticket["task_id"] not in {"T1.1", "T2.1"} for ticket in state["tickets"])
    assert state["status"] == "failed"


def test_invalid_coding_task_id_is_a_config_error_without_attempts(tmp_path: Path) -> None:
    """B1 / D-058: the spec id regex is enforced before any worktree is cut."""
    orchestrator = _orchestrator(tmp_path, planner=_BadIdPlanner(), executor=_LeakExecutor())

    _assert_config_error(orchestrator, "bad id")

    run_dir = next((tmp_path / "runs").iterdir())
    state = _read_json(run_dir / "state.json")
    assert all(task["kind"] != "coding" for task in state["tasks"])
    assert all(ticket["task_id"] != "1bad" for ticket in state["tickets"])
    assert state["status"] == "failed"


def test_planning_id_conflict_is_an_explicit_config_error(tmp_path: Path) -> None:
    """B1: a coding id equal to a planning id must fail loudly, never be skipped."""
    orchestrator = _orchestrator(tmp_path, planner=_ConflictIdPlanner(), executor=_LeakExecutor())

    with pytest.raises(ValueError, match="duplicate task id"):
        orchestrator.run_to_completion("conflict")

    run_dir = next((tmp_path / "runs").iterdir())
    state = _read_json(run_dir / "state.json")
    assert state["status"] == "failed"
    assert all(task["kind"] != "coding" for task in state["tasks"])
    assert all(ticket["kind"] != "coding" for ticket in state["tickets"])


def test_failed_dependency_blocks_only_its_downstream(tmp_path: Path) -> None:
    """D-053 local blocking: T1.1 fails; T1.2 is BLOCKED, never dispatched."""
    orchestrator = _orchestrator(
        tmp_path, planner=_DependentFirstPlanner(), executor=_LeakExecutor()
    )

    run_dir = orchestrator.run_to_completion("blocked")

    state = _read_json(run_dir / "state.json")
    tasks = {task["id"]: task for task in state["tasks"]}
    assert tasks["T1.1"]["status"] == "NEEDS_HUMAN"
    assert tasks["T1.1"]["attempt"] == 3
    assert tasks["T1.2"]["status"] == "BLOCKED"
    assert tasks["T1.2"]["attempt"] == 0
    assert all(ticket["task_id"] != "T1.2" for ticket in state["tickets"])
    assert state["status"] == "needs_human"


def test_second_needs_human_pauses_the_coding_loop(tmp_path: Path) -> None:
    """D-053 global double kill: the third independent task is not dispatched."""
    orchestrator = _orchestrator(
        tmp_path, planner=_ThreeIndependentPlanner(), executor=_LeakExecutor()
    )

    run_dir = orchestrator.run_to_completion("pause")

    state = _read_json(run_dir / "state.json")
    tasks = {task["id"]: task for task in state["tasks"]}
    assert (tasks["T1.1"]["status"], tasks["T2.1"]["status"]) == ("NEEDS_HUMAN", "NEEDS_HUMAN")
    assert tasks["T3.1"]["status"] == "READY"
    assert tasks["T3.1"]["attempt"] == 0
    assert state["status"] == "paused"
    assert all(ticket["task_id"] != "T3.1" for ticket in state["tickets"])
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is None
