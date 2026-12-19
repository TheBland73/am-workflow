"""单测：graph.json 生成与两段式冻结（工单 7；D-043 / D-044 / G-55）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from se.orchestrator import GraphBuilder, RunStore

pytestmark = pytest.mark.unit

NODE_TYPES = frozenset(
    "start end verify execute discussion evaluation gate review decision rework merge human".split()
)
PLANNING_IDS = [
    "P-DISCUSSION",
    "P-GOAL",
    "P-PROPOSAL",
    "P-EVALUATION",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
]
PLANNING_DEPS = {
    "P-DISCUSSION": [],
    "P-GOAL": ["P-DISCUSSION"],
    "P-PROPOSAL": ["P-GOAL"],
    "P-EVALUATION": ["P-PROPOSAL"],
    "P-REQUIREMENT": ["P-EVALUATION"],
    "P-SPEC": ["P-REQUIREMENT"],
    "P-DESIGN": ["P-SPEC"],
    "P-TEST": ["P-SPEC"],
    "P-TASK": ["P-DESIGN", "P-TEST"],
}
FIXED_NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)


def _new_run(tmp_path: Path) -> Path:
    return RunStore(tmp_path / "runs").create_run(idea="graph")


def _read(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "graph.json").read_text(encoding="utf-8"))


def _task(task_id: str = "T2.1") -> dict[str, Any]:
    return {
        "id": task_id,
        "phase": "P2",
        "kind": "coding",
        "playbook": "coding.v1",
        "deps": ["P-TASK"],
        "allowed_files": ["src/app.py"],
        "anchors": {"design_section": "1.2"},
    }


def test_template_freeze_writes_three_workflow_parts_and_planning_tasks(
    tmp_path: Path,
) -> None:
    run_dir = _new_run(tmp_path)
    assert (
        GraphBuilder(run_dir, clock=lambda: FIXED_NOW).freeze_template() == run_dir / "graph.json"
    )
    graph = _read(run_dir)
    assert set(graph) == {"workflow", "tasks", "template_frozen_at", "task_graph_sealed_at"}
    workflow = graph["workflow"]
    assert set(workflow) == {"nodes", "edges", "playbooks"}
    node_ids = {node["id"] for node in workflow["nodes"]}
    assert {node["type"] for node in workflow["nodes"]} <= NODE_TYPES
    assert all(edge["from"] in node_ids and edge["to"] in node_ids for edge in workflow["edges"])
    assert all(edge.get("condition") in (None, "pass", "fail") for edge in workflow["edges"])
    assert {
        "discussion.v1",
        "doc-goal.v1",
        "doc-proposal.v1",
        "evaluation.v1",
        "task-plan.v1",
        "coding.v1",
        "test-code.v1",
    } <= set(workflow["playbooks"])
    assert [task["id"] for task in graph["tasks"]] == PLANNING_IDS
    assert {task["id"]: task["deps"] for task in graph["tasks"]} == PLANNING_DEPS
    nodes_by_id = {node["id"]: node for node in workflow["nodes"]}
    assert nodes_by_id["N_evaluation"]["type"] == "evaluation"
    assert nodes_by_id["N_evaluation"]["label"] == "Evaluation"
    assert workflow["playbooks"]["evaluation.v1"] == {
        "entry": "N_evaluation",
        "retry_entry": "N_evaluation",
        "nodes": ["N_evaluation", "N_evaluation_verify"],
    }
    assert set(workflow["playbooks"]["doc-goal.v1"]["nodes"]) == {
        "N_goal_verify",
        "N_goal_execute",
        "N_goal_audit",
    }
    edge_pairs = {(edge["from"], edge["to"]) for edge in workflow["edges"]}
    for chain in (
        ("N_start", "N_goal_verify"),
        ("N_goal_verify", "N_goal_execute"),
        ("N_goal_execute", "N_goal_audit"),
        ("N_goal_audit", "N_end"),
        ("N_start", "N_evaluation"),
        ("N_evaluation", "N_evaluation_verify"),
        ("N_evaluation_verify", "N_end"),
    ):
        assert chain in edge_pairs
    assert all(task["phase"] == "planning" for task in graph["tasks"])
    assert graph["template_frozen_at"] == "2026-12-12T00:00:00Z"
    assert graph["task_graph_sealed_at"] is None


def test_seal_tasks_appends_tasks_without_touching_the_workflow(tmp_path: Path) -> None:
    run_dir = _new_run(tmp_path)
    builder = GraphBuilder(run_dir)
    builder.freeze_template()
    before = _read(run_dir)
    builder.seal_tasks([_task()])
    after = _read(run_dir)
    assert after["workflow"] == before["workflow"]
    assert [task["id"] for task in after["tasks"]] == [*PLANNING_IDS, "T2.1"]
    assert after["tasks"][-1] == {**_task(), "retry_limit": 3}
    assert after["template_frozen_at"] == before["template_frozen_at"]
    assert after["task_graph_sealed_at"].endswith("Z")
    with pytest.raises(RuntimeError, match="sealed"):
        builder.seal_tasks([_task("T2.2")])


def test_repeated_freeze_is_byte_identical(tmp_path: Path) -> None:
    run_dir = _new_run(tmp_path)
    graph_path = run_dir / "graph.json"
    builder = GraphBuilder(run_dir)
    builder.freeze_template()
    template = graph_path.read_bytes()
    builder.freeze_template()
    assert graph_path.read_bytes() == template
    builder.seal_tasks([_task()])
    sealed = graph_path.read_bytes()
    builder.seal_tasks([_task()])
    assert graph_path.read_bytes() == sealed
