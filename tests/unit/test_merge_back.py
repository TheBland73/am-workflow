"""Unit: #31 merge-back (commit, rebase/probe, no-ff merge, changelog, conflict).

Only package-root public entries are imported. Each test drives a real
orchestrator over a temporary git repository; the coding executor writes
``src/app.py`` and (for the move/conflict cases) advances ``project/main``
behind the worktree's back.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit


def _git(project: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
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
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _changelog_lines(run_dir: Path) -> list[str]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _orchestrator(tmp_path: Path, executor: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=executor,
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )


class _Coder:
    """Write an untracked ``src/app.py`` and return a contract-valid envelope."""

    def __init__(self, *, main_file: str | None = None, main_text: str = "") -> None:
        self._main_file = main_file
        self._main_text = main_text
        self.calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del on_start
        self.calls += 1
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text(
            "def main():\n    print('merge-back-marker')\n", encoding="utf-8"
        )
        if self._main_file is not None:
            project = run_dir / "project"
            path = project / self._main_file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self._main_text, encoding="utf-8")
            _git(project, "add", self._main_file)
            _git(project, "commit", "--no-verify", "-m", "advance main")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "merge-back coder",
            },
        }


class _DirtyBuildCoder(_Coder):
    """Write the allowed source plus the caches a real Flutter run leaves."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        result = super().run(ticket, run_dir, on_start=on_start)
        worktree = Path(str(ticket["worktree"]))
        for relative in (
            ".dart_tool/flutter_build/cache.bin",
            "build/test_cache/large.cache.dill",
            "android/.kotlin/sessions/session.bin",
            "android/app/build/intermediates/huge.flat",
        ):
            path = worktree / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"generated-cache")
        return result


def test_successful_attempt_merges_no_ff_and_logs_merge_commit(tmp_path: Path) -> None:
    executor = _Coder()

    run_dir = _orchestrator(tmp_path, executor).run_to_completion("merge success")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert task["attempt"] == 1
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["PASS"]
    assert state["status"] == "completed"
    assert _read_json(run_dir / "manifest.json")["sealed_at"]

    project = run_dir / "project"
    main_sha = _git(project, "rev-parse", "main").stdout.strip()
    parents = _git(project, "rev-list", "--parents", "-n", "1", main_sha).stdout.split()
    assert len(parents) == 3
    assert "merge-back-marker" in _git(project, "show", "main:src/app.py").stdout
    assert _git(project, "status", "--porcelain").stdout == ""

    lines = _changelog_lines(run_dir)
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["commit"] == main_sha
    assert entry["files_modified"] == [{"path": "src/app.py", "change": "created"}]
    assert entry["review_evidence"] == "artifacts/review/T1.1.md"

    events = _events(run_dir)
    merge_event = next(event for event in events if event["event"] == "merge_completed")
    assert merge_event["commit"] == main_sha
    assert merge_event["ticket"] == "T1.1-a1-N_code"
    assert merge_event["files_modified"] == [{"path": "src/app.py", "change": "created"}]
    changelog_event = next(event for event in events if event["event"] == "changelog_appended")
    assert changelog_event["commit"] == main_sha
    assert changelog_event["changelog_seq"] == 1
    assert changelog_event["status"] == "SUCCESS"

    worktree = tmp_path / ".se" / "worktrees" / run_dir.name / "T1.1-a1-N_code"
    assert not worktree.exists()


def test_merge_commits_only_ticket_paths_and_ignores_generated_flutter_caches(
    tmp_path: Path,
) -> None:
    executor = _DirtyBuildCoder()

    run_dir = _orchestrator(tmp_path, executor).run_to_completion("scoped merge")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert state["status"] == "completed"
    project = run_dir / "project"
    tracked = _git(project, "ls-files").stdout.splitlines()
    assert "src/app.py" in tracked
    assert not any(
        path.startswith((".dart_tool/", "build/", "android/.kotlin/", "android/app/build/"))
        for path in tracked
    )
    assert _git(project, "status", "--porcelain").stdout == ""
    entry = json.loads(_changelog_lines(run_dir)[0])
    assert entry["files_modified"] == [{"path": "src/app.py", "change": "created"}]


def test_main_advance_is_rebased_before_no_ff_merge(tmp_path: Path) -> None:
    executor = _Coder(main_file="notes/advance.txt", main_text="advance-31\n")

    run_dir = _orchestrator(tmp_path, executor).run_to_completion("merge advance")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["PASS"]

    project = run_dir / "project"
    advance = _git(project, "rev-parse", "main^0").stdout.strip()
    assert "advance-31" in _git(project, "show", f"{advance}^:notes/advance.txt").stdout
    merge_sha = _git(project, "rev-parse", "main").stdout.strip()
    parents = _git(project, "rev-list", "--parents", "-n", "1", merge_sha).stdout.split()
    assert len(parents) == 3
    advance_sha = _git(project, "rev-parse", "main^1").stdout.strip()
    branch_sha = next(parent for parent in parents[1:] if parent != advance_sha)
    assert _git(project, "merge-base", "--is-ancestor", advance_sha, branch_sha).returncode == 0
    assert "merge-back-marker" in _git(project, "show", "main:src/app.py").stdout
    assert _git(project, "status", "--porcelain").stdout == ""
    entry = json.loads(_changelog_lines(run_dir)[0])
    assert entry["commit"] == merge_sha
    assert [item["path"] for item in entry["files_modified"]] == ["src/app.py"]


def test_rebase_conflict_is_merge_conflict_and_preserves_scene(tmp_path: Path) -> None:
    executor = _Coder(main_file="src/app.py", main_text="main-version\n")

    run_dir = _orchestrator(tmp_path, executor).run_to_completion("merge conflict")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 1
    assert len(task["attempts"]) == 1
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["MERGE_CONFLICT"]
    assert state["status"] == "needs_human"
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is None

    events = _events(run_dir)
    names = [event["event"] for event in events]
    assert names.count("retry_scheduled") == 0
    assert names.count("quarantine_created") == 0
    assert _changelog_lines(run_dir) == []

    project = run_dir / "project"
    main_sha = _git(project, "rev-parse", "main").stdout.strip()
    assert "main-version" in _git(project, "show", "main:src/app.py").stdout
    assert _git(project, "status", "--porcelain").stdout == ""
    advance = _git(project, "log", "-1", "--format=%s", main_sha).stdout.strip()
    assert advance == "advance main"

    worktree = tmp_path / ".se" / "worktrees" / run_dir.name / "T1.1-a1-N_code"
    assert worktree.is_dir()
    coder_ticket = next(ticket for ticket in state["tickets"] if ticket["id"] == "T1.1-a1-N_code")
    assert coder_ticket["status"] == "DONE"
    assert coder_ticket["worktree"] == str(worktree)
    assert (run_dir / "artifacts" / "review" / "T1.1.md").is_file()
    assert executor.calls == 1
