"""Unit: contract failures leave no RUNNING ticket behind (D-088)."""

from __future__ import annotations
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast
import pytest
from se.config import load_config
from se.orchestrator import Orchestrator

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


class _NonMappingExecutor:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return cast(Mapping[str, Any], None)


def _orchestrator(tmp_path: Path) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_NonMappingExecutor(),
        probe=lambda ticket, run_dir: 0,
    )


def test_non_mapping_outcome_is_contract_failure(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    run_dir = orchestrator.start("non-mapping", tickets=[TICKET])
    result = orchestrator.run_once()
    assert result is not None
    assert result["status"] == "FAILED"
    assert result["error"] == "executor returned NoneType, expected Mapping"
    assert result["pid"] is None
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["running"] == []
    assert state["tickets"][0]["status"] == "FAILED"
    assert state["tasks"][0]["status"] == "NEEDS_HUMAN"
    assert state["tasks"][0]["attempts"][0]["outcome"] == "FAIL_CONTRACT"


def test_seeded_task_uses_registered_v1_playbook(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    run_dir = orchestrator.start("playbook", tickets=[TICKET])
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["tasks"][0]["playbook"] == "coding.v1"
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    created = next(event for event in events if event["event"] == "task_created")
    assert created["playbook"] == "coding.v1"
