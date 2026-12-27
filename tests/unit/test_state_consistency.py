"""T04: sealing is a verdict over durable state, never a consequence of time."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from se.orchestrator import Sealer

pytestmark = pytest.mark.unit


def _state(**updates: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "run_id": "run-t04",
        "status": "completed",
        "queue": [],
        "running": [],
        "tasks": [{"id": "T1.1", "status": "DONE"}],
        "tickets": [{"id": "T1.1-a1-N_code", "status": "DONE"}],
        "evaluation": {"status": "accepted"},
    }
    state.update(updates)
    return state


def _write(root: Path, state: dict[str, Any]) -> bytes:
    root.mkdir(parents=True)
    (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
    manifest = {"run_id": "run-t04", "sealed_at": None}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return (root / "manifest.json").read_bytes()


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"tasks": [{"id": "T1.1", "status": "FAILED"}]}, "未完成任务"),
        (
            {"tasks": [{"id": "T1.1", "status": "DONE"}, {"id": "T2.1", "status": "READY"}]},
            "未完成任务",
        ),
        ({"tickets": [{"id": "T1.1-a1-N_code", "status": "QUEUED"}]}, "未结束 ticket"),
        ({"evaluation": {"status": "waiting"}}, "验收尚未接受"),
        ({"running": [{"task_id": "T1.1", "pid": 1234}]}, "悬空 running/queue"),
        ({"queue": ["T2.1"]}, "悬空 running/queue"),
    ],
)
def test_sealer_rejects_completed_state_with_unfinished_work(
    tmp_path: Path, updates: dict[str, Any], reason: str
) -> None:
    root = tmp_path / "run-t04"
    original = _write(root, _state(**updates))
    with pytest.raises(ValueError, match=reason):
        Sealer(root).seal()
    assert (root / "manifest.json").read_bytes() == original


@pytest.mark.parametrize("kind", ["tasks", "tickets"])
def test_sealer_rejects_failed_state_with_dangling_running(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "run-t04"
    original = _write(
        root, _state(status="failed", **{kind: [{"id": "T1.1", "status": "RUNNING"}]})
    )
    with pytest.raises(ValueError, match="可调度/运行中工作"):
        Sealer(root).seal()
    assert (root / "manifest.json").read_bytes() == original


@pytest.mark.parametrize(
    "updates",
    [
        {"tasks": [{"id": "T2.1", "status": "READY"}]},
        {"tasks": [{"id": "T2.1", "status": "TODO"}]},
        {"tickets": [{"id": "T2.1-a1-N_code", "status": "QUEUED"}]},
        {"queue": ["T2.1"]},
    ],
)
def test_sealer_rejects_failed_state_with_schedulable_work(
    tmp_path: Path, updates: dict[str, Any]
) -> None:
    root = tmp_path / "run-t04"
    original = _write(root, _state(status="failed", **updates))
    with pytest.raises(ValueError, match="可调度/运行中工作"):
        Sealer(root).seal()
    assert (root / "manifest.json").read_bytes() == original


@pytest.mark.parametrize(
    "updates",
    [
        {"tasks": "corrupt"},
        {"tickets": "corrupt"},
        {"queue": "corrupt"},
        {"running": "corrupt"},
        {"tasks": ["corrupt"]},
        {"evaluation": "corrupt"},
        {"evaluation": {}},
    ],
)
def test_sealer_rejects_corrupt_fields_not_legacy_missing_fields(
    tmp_path: Path, updates: dict[str, Any]
) -> None:
    root = tmp_path / "run-t04"
    original = _write(root, _state(**updates))
    with pytest.raises(ValueError, match="字段损坏|验收尚未接受"):
        Sealer(root).seal()
    assert (root / "manifest.json").read_bytes() == original


def test_sealer_rejects_nonterminal_state_before_writing(tmp_path: Path) -> None:
    root = tmp_path / "run-t04"
    original = _write(root, _state(status="paused"))
    with pytest.raises(ValueError, match="非终态"):
        Sealer(root).seal()
    assert (root / "manifest.json").read_bytes() == original
