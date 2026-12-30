"""Unit: readable changelog metadata travels from task.md to the run record."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit


class _Planner(PlanningExecutor):
    """Replace only the generated task list, keeping the real public envelope shape."""

    def __init__(self, body: str) -> None:
        self._body = body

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
        payload["document"] = head + self._body
        result["payload"] = payload
        return dict(outcome, result=result)


class _Coder:
    """Create each ticket's sole allowed file and return a contract-valid envelope."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        relative = str(ticket["allowed_files"][0])
        worktree = Path(str(ticket["worktree"]))
        target = worktree / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("VALUE = 1\n", encoding="utf-8")
        change = (
            "modified"
            if target.is_file() and relative == "src/app.py" and _tracked(worktree, relative)
            else "created"
        )
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": relative, "change": change}],
                "evidence": [{"type": "log", "ref": relative, "summary": "created"}],
                "payload": {},
                "self_report": "metadata test coder",
            },
        }


def _tracked(worktree: Path, relative: str) -> bool:
    import subprocess

    return (
        subprocess.run(
            ["git", "-C", str(worktree), "ls-files", "--error-unmatch", relative],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def _line(task_id: str, title: str, *, deps: str = "-", suffix: str = "") -> str:
    return (
        f"- [ ] {task_id} {title} <!-- id: {task_id}; kind: coding; deps: {deps}; "
        "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
        f"retry-limit: 3; scope: app{suffix} -->\n"
    )


def _run(tmp_path: Path, body: str) -> Path:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_Coder(),
        direct_executor=_Planner(body),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    return orchestrator.run_to_completion("readable changelog")


def test_explicit_type_and_legacy_task_survive_state(tmp_path: Path) -> None:
    body = (
        "## Phase 1\n\n"
        + _line("T1.1", "修复登录超时问题", suffix="; change-type: fix")
        + "\n## Phase 2\n\n"
        + _line("T2.1", "展示历史记录", deps="T1.1")
    )

    run_dir = _run(tmp_path, body)

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    tasks = {task["id"]: task for task in state["tasks"]}
    assert tasks["T1.1"]["title"] == "修复登录超时问题"
    assert tasks["T1.1"]["change_type"] == "fix"
    assert tasks["T2.1"]["title"] == "展示历史记录"
    assert "change_type" not in tasks["T2.1"]

    records = [
        json.loads(line)
        for line in (run_dir / "artifacts" / "changelog.ndjson")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    code_records = {
        record["task_id"]: record for record in records if record.get("source") == "code"
    }
    assert code_records["T1.1"]["title"] == "修复登录超时问题"
    assert code_records["T1.1"]["change_type"] == "fix"
    assert code_records["T2.1"]["title"] == "展示历史记录"
    assert "change_type" not in code_records["T2.1"]

    markdown = (run_dir / "artifacts" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "### Added\n\n- 展示历史记录（T2.1 · " in markdown
    assert "### Changed\n\n- （无）\n\n### Fixed" in markdown
    assert "### Fixed\n\n- 修复登录超时问题（T1.1 · " in markdown
    assert "src/app.py" not in markdown


def test_unknown_change_type_is_rejected_before_any_attempt(tmp_path: Path) -> None:
    body = "## Phase 1\n\n" + _line("T1.1", "修复登录超时问题", suffix="; change-type: guess")
    with pytest.raises(ValueError, match="unknown change-type"):
        _run(tmp_path, body)

    run_dir = next((tmp_path / "runs").iterdir())
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert all(task.get("kind") != "coding" for task in state["tasks"])
    assert all(ticket.get("task_id") != "T1.1" for ticket in state["tickets"])
