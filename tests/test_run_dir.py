"""Tests for the empty run directory (ticket 2, D-015, D-016)."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from se.orchestrator import RunStore

pytestmark = pytest.mark.unit

RUN_ID_RE = re.compile(r"^\d{8}T\d{12}Z-[0-9a-f]{8}$")
REQUIRED_DIRECTORIES = (
    "artifacts",
    "logs",
    "quarantine",
    "control",
    "control/done",
    "control/rejected",
    "project",
)
REQUIRED_FILES = (
    "manifest.json",
    "state.json",
    "events.jsonl",
)
STATE_KEYS = set(
    "run_id seq status project_path graph_ref config versions "
    "tasks tickets running queue quarantine".split()
)
FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_create_run_builds_the_d015_layout(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")

    run_dir = store.create_run()

    assert run_dir.parent == tmp_path / "runs"
    assert RUN_ID_RE.fullmatch(run_dir.name), run_dir.name
    for relative in REQUIRED_DIRECTORIES:
        assert (run_dir / relative).is_dir(), relative
    for name in REQUIRED_FILES:
        assert (run_dir / name).is_file(), name
    assert (run_dir / "events.jsonl").read_text(encoding="utf-8") == ""
    assert not list((run_dir / "project").iterdir())
    assert not list(run_dir.rglob("*.tmp"))


def test_state_json_has_the_initial_shape(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW)

    run_dir = store.create_run(
        config={"max_concurrency": 3},
        versions={"harness": "claude 2.1.341"},
    )
    state = _read_json(run_dir / "state.json")

    assert set(state) == STATE_KEYS
    assert state["run_id"] == run_dir.name
    assert state["seq"] == 1
    assert state["status"] == "running"
    assert state["graph_ref"] == "graph.json"
    assert state["project_path"] == (run_dir / "project").as_posix()
    assert state["config"] == {"max_concurrency": 3}
    assert state["versions"] == {"harness": "claude 2.1.341"}
    for key in ("tasks", "tickets", "running", "queue", "quarantine"):
        assert state[key] == [], key


def test_manifest_records_inputs_and_starts_unsealed(tmp_path: Path) -> None:
    roles = [{"role": "coder", "model": "fake", "executor": "cli"}]
    store = RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW)

    run_dir = store.create_run(
        idea="build a calculator",
        config={"max_concurrency": 3},
        versions={"git": "2.52.0"},
        roles=roles,
    )
    manifest = _read_json(run_dir / "manifest.json")

    assert manifest["run_id"] == run_dir.name
    assert manifest["idea"] == "build a calculator"
    assert manifest["project_path"] == (run_dir / "project").as_posix()
    assert manifest["config"] == {"max_concurrency": 3}
    assert manifest["versions"] == {"git": "2.52.0"}
    assert manifest["roles"] == roles
    assert manifest["sealed_at"] is None
    created_at = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
    assert created_at == FIXED_NOW


def test_same_timestamp_still_yields_two_separate_runs(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW)

    first = store.create_run(idea="first")
    first_state = (first / "state.json").read_text(encoding="utf-8")
    second = store.create_run(idea="second")

    assert first != second
    assert RUN_ID_RE.fullmatch(first.name)
    assert RUN_ID_RE.fullmatch(second.name)
    assert first.is_dir() and second.is_dir()
    assert (first / "state.json").read_text(encoding="utf-8") == first_state
    assert _read_json(first / "manifest.json")["idea"] == "first"
    assert _read_json(second / "manifest.json")["idea"] == "second"


def test_graph_and_layout_belong_to_their_owners_not_run_creation(
    tmp_path: Path,
) -> None:
    store = RunStore(tmp_path / "runs")

    run_dir = store.create_run()

    # D-043: two-phase freeze owns graph.json; spec-ui §6.2: F owns layout.json.
    assert not (run_dir / "graph.json").exists()
    assert not (run_dir / "layout.json").exists()


def test_colliding_run_id_never_overwrites(tmp_path: Path, monkeypatch: Any) -> None:
    tokens = iter([uuid.UUID(int=1), uuid.UUID(int=1), uuid.UUID(int=2)])
    monkeypatch.setattr(uuid, "uuid4", lambda: next(tokens))
    store = RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW)

    first = store.create_run(idea="first")
    first_state = (first / "state.json").read_text(encoding="utf-8")
    second = store.create_run(idea="second")

    assert second.name != first.name
    assert (first / "state.json").read_text(encoding="utf-8") == first_state
