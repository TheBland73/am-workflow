"""Unit: #33 control channel pause/resume and public wait_for_control switch."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

import se
from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _place(control: Path, name: str, payload: str | Mapping[str, Any]) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


class _NoopExecutor:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return {}


def _orch(tmp_path: Path, **kwargs: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        **kwargs,
    )


def test_run_once_consumes_pause_rejects_and_dedupes(tmp_path: Path) -> None:
    orchestrator = _orch(tmp_path, executor=_NoopExecutor(), probe=lambda ticket, run_dir: 0)
    run_dir = orchestrator.start("control")
    control = run_dir / "control"

    _place(control, "001-pause.json", {"type": "pause", "kill_running": False, "extra": "ignored"})
    assert orchestrator.run_once() is None
    state = _json(run_dir / "state.json")
    assert state["status"] == "paused"
    assert (control / "done" / "001-pause.json").is_file()
    status = [e for e in _events(run_dir) if e["event"] == "run_status_changed"][-1]
    assert (status["from"], status["to"]) == ("running", "paused")
    assert status["needs_human_count"] == 0 and status["reason"]

    nested = control / "nested"
    nested.mkdir()
    nested_cmd = nested / "ignored.json"
    nested_cmd.write_text(json.dumps({"type": "resume"}), encoding="utf-8")
    ignored_txt = control / "ignored.txt"
    ignored_txt.write_text(json.dumps({"type": "resume"}), encoding="utf-8")
    bad = {
        "002-bad.json": "{ this is not valid json",
        "003-bad-type.json": json.dumps({"type": "bogus"}),
        "004-bad-kill.json": json.dumps({"type": "pause", "kill_running": "yes"}),
        "005-missing-type.json": json.dumps({"kill_running": False}),
    }
    for name, text in bad.items():
        _place(control, name, text)
    assert orchestrator.run_once() is None
    for name in bad:
        assert not (control / name).exists()
        assert (control / "rejected" / name).is_file()
        reason = _json(control / "rejected" / f"{name[:-5]}.reason.json")
        assert reason["code"] == "INVALID_COMMAND"
        assert isinstance(reason["message"], str) and reason["message"].strip()
        assert isinstance(reason["at"], str) and reason["at"].strip()
    assert nested_cmd.is_file() and ignored_txt.is_file()
    assert _json(run_dir / "state.json")["status"] == "paused"

    # Rejected files do not own the idempotency key: same name can be resubmitted.
    _place(control, "002-bad.json", {"type": "resume", "unknown": "ignored"})
    assert orchestrator.run_once() is None
    assert _json(run_dir / "state.json")["status"] == "running"
    assert (control / "done" / "002-bad.json").is_file()

    # A pending file whose name is already in done/ is discarded, never executed.
    _place(control, "006-pause.json", {"type": "pause"})
    assert orchestrator.run_once() is None
    assert _json(run_dir / "state.json")["status"] == "paused"
    _place(control, "006-pause.json", {"type": "resume"})
    assert orchestrator.run_once() is None
    assert not (control / "006-pause.json").exists()
    assert _json(control / "done" / "006-pause.json")["type"] == "pause"
    assert _json(run_dir / "state.json")["status"] == "paused"


class _PausingPlanner(PlanningExecutor):
    """Planning executor that persists a pause command during P-DISCUSSION."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] == "P-DISCUSSION":
            control = run_dir / "control"
            _place(control, "pause-during-discussion.json", {"type": "pause"})
        return outcome


def test_planning_pause_stops_before_freeze_and_returns_unsealed(tmp_path: Path) -> None:
    orchestrator = _orch(
        tmp_path,
        direct_executor=_PausingPlanner(),
        doc_verify=PlanningExecutor.verify,
    )
    run_dir = orchestrator.run_to_completion("pause planning")

    state = _json(run_dir / "state.json")
    assert state["status"] == "paused"
    tickets = state["tickets"]
    assert [ticket["task_id"] for ticket in tickets] == ["P-DISCUSSION"]
    assert all(ticket["task_id"] != "P-PROPOSAL" for ticket in tickets)
    assert (run_dir / "control" / "done" / "pause-during-discussion.json").is_file()
    assert (run_dir / "artifacts" / "discussion.md").is_file()
    assert not (run_dir / "artifacts" / "proposal.md").exists()
    assert _json(run_dir / "manifest.json")["sealed_at"] is None
    assert not _json(run_dir / "graph.json").get("task_graph_sealed_at")


def test_se_run_only_passes_wait_for_control_when_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[dict[str, Any]] = []

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            del runs_dir, kwargs

        def run_to_completion(self, idea: str, **kwargs: Any) -> Path:
            del idea
            captured.append(dict(kwargs))
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        f'[harness]\nclaude_bin = {json.dumps(sys.executable)}\nclaude_args = ["-c", "pass"]\n',
        encoding="utf-8",
    )
    config = load_config(config_path)

    assert se.run("default", config=config, runs_dir=tmp_path / "runs") == Path("captured-run")
    assert captured[-1] == {}
    assert se.run(
        "wait",
        config=config,
        runs_dir=tmp_path / "runs",
        wait_for_control=True,
    ) == Path("captured-run")
    assert captured[-1] == {"wait_for_control": True}
