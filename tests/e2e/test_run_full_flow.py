"""e2e: ``se run --idea`` 在一条命令内跑完最小完整链路（工单 8；D-090）。

The subprocess is the real CLI entry (`python -m se`), not an internal call, so
this covers the same observable result as the #8 verify: a completed run,
a frozen `graph.json`, and a non-empty `events.jsonl`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from se.contracts import check_refs

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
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


def _run_cli(cwd: Path, idea: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), env.get("PYTHONPATH")) if part)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "se", "run", "--idea", idea],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_cli_run_completes_the_flow_in_one_command(tmp_path: Path, fake_harness_toml) -> None:
    (tmp_path / "se.toml").write_text(
        fake_harness_toml(tmp_path / "harness") + "\n", encoding="utf-8"
    )
    completed = _run_cli(tmp_path, "跑一次")

    assert completed.returncode == 0, completed.stderr
    assert "Traceback" not in completed.stderr
    # stdout carries exactly the run-id; logs must go to stderr.
    run_id = completed.stdout.strip()
    assert run_id and "\n" not in run_id

    run_dir = tmp_path / "runs" / run_id
    state = _read_json(run_dir / "state.json")
    assert state["status"] == "completed"
    assert state["run_id"] == run_id
    # The frozen planning tasks plus the sealed coding task are the runtime view
    # (spec-orchestrator §4.1; 15c runs T1.1).
    assert [task["id"] for task in state["tasks"]] == [*PLANNING_IDS, "T1.1"]
    assert all(task["status"] == "DONE" for task in state["tasks"])
    # DONE is derived from the ticket chain, not asserted directly.
    for task in state["tasks"]:
        assert task["attempt"] == 1
        assert [attempt["outcome"] for attempt in task["attempts"]] == ["PASS"]
    # #39a: P-DISCUSSION dispatches one real ticket per speech; #45 adds P-GOAL
    # and three evaluator seats for P-EVALUATION; #30 adds reviewer.
    expected_tickets = (
        ["P-DISCUSSION"] * 3
        + ["P-GOAL", "P-PROPOSAL"]
        + ["P-EVALUATION"] * 3
        + [
            "P-REQUIREMENT",
            "P-SPEC",
            "P-DESIGN",
            "P-TEST",
            "P-TASK",
            "T1.1",
            "T1.1",
        ]
    )
    assert [ticket["task_id"] for ticket in state["tickets"]] == expected_tickets
    assert all(ticket["status"] == "DONE" for ticket in state["tickets"])
    evaluation = state["evaluation"]
    assert evaluation["status"] == "accepted"
    assert evaluation["current_evaluation_id"] == "eval-0001"
    assert evaluation["current_acceptance_id"] == "acceptance-0001"
    assert evaluation["last_decision_id"] == "evaldec-0001"
    assert evaluation["revisions_used"] == 0
    assert evaluation["max_revisions"] == 2
    eval_task = next(task for task in state["tasks"] if task["id"] == "P-EVALUATION")
    assert eval_task["status"] == "DONE"
    assert eval_task["evaluation_acceptance_id"] == "acceptance-0001"
    evaluator_tickets = [
        ticket for ticket in state["tickets"] if ticket.get("response_kind") == "evaluation_review"
    ]
    assert len(evaluator_tickets) == 3
    for ticket in evaluator_tickets:
        seat = ticket["evaluation_seat"]
        prompt = ticket["prompt"]
        assert ticket["evaluation_id"] == "eval-0001"
        assert ticket["round_no"] == 1
        assert f'review_id="eval-0001/{seat}/R1"' in prompt
        assert 'evaluation_id="eval-0001"' in prompt
        assert 'cycle_id="ecycle-0001"' in prompt
        assert "round_no=1" in prompt
        assert f'seat="{seat}"' in prompt
        assert '"proposal_revision_id": "proposal-0001-r1"' in prompt
        assert '"plan_id": "evalplan-0001"' in prompt
        assert f'findings[].id 必须以 "eval-0001/{seat}/F" 开头' in prompt
        assert "prior_finding_reviews 必须恰好覆盖本席旧阻断项 id：[]" in prompt

    graph = _read_json(run_dir / "graph.json")
    assert set(graph["workflow"]) == {"nodes", "edges", "playbooks"}
    review_node = next(node for node in graph["workflow"]["nodes"] if node["id"] == "N_review")
    assert review_node["role"] == "reviewer"
    assert review_node["type"] == "review"
    assert graph["template_frozen_at"]
    # D-043 phase two: task.md validated -> task graph sealed.
    assert graph["task_graph_sealed_at"]

    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert events
    names = [event["event"] for event in events]
    assert names[0] == "run_started"
    assert names[1] == "template_frozen"
    for name in (
        "goal_snapshot_frozen",
        "evaluation_round_started",
        "evaluation_decision_recorded",
        "evaluation_acceptance_recorded",
    ):
        assert names.count(name) == 1, name
    assert names.count("evaluation_review_completed") == 3
    assert names.count("evaluation_author_revised") == 0
    derived = [event for event in events if event["event"] == "outcome_derived"]
    assert [event["outcome"] for event in derived] == ["PASS"] * 15
    assert len([event for event in derived if event["task_id"] == "P-EVALUATION"]) == 4
    frozen = events[1]
    assert frozen["template_frozen_at"] == graph["template_frozen_at"]
    assert frozen["node_count"] == len(graph["workflow"]["nodes"])
    assert frozen["edge_count"] == len(graph["workflow"]["edges"])
    assert frozen["planning_task_ids"] == PLANNING_IDS
    created = [event for event in events if event["event"] == "task_created"]
    assert [event["task_id"] for event in created] == [*PLANNING_IDS, "T1.1"]
    finished = [event for event in events if event["event"] == "ticket_finished"]
    assert [event["task_id"] for event in finished] == expected_tickets
    assert all(event["status"] == "DONE" for event in finished)
    # spec-ui event 14: phase two emits the task-area seal with its four fields.
    sealed_event = next(event for event in events if event["event"] == "task_graph_sealed")
    assert sealed_event["task_graph_sealed_at"] == graph["task_graph_sealed_at"]
    assert sealed_event["task_count"] == len(graph["tasks"])
    # #10: the sealed task area now carries the parsed task.md coding item.
    assert sealed_event["coding_task_count"] == 1
    assert sealed_event["test_code_task_count"] == 0
    assert names.index("task_graph_sealed") < names.index("run_completed")
    assert names[-2:] == ["run_status_changed", "run_completed"]
    completed = events[-1]
    assert completed["task_count"] == len(PLANNING_IDS) + 1
    assert completed["changelog_path"] == "artifacts/CHANGELOG.md"
    assert completed["completed_at"] and completed["sealed"] is True
    for event in events:
        assert event["run_id"] == run_id
        assert event["seq"] >= 1 and event["ts"]

    manifest = _read_json(run_dir / "manifest.json")
    assert manifest["sealed_at"] == completed["completed_at"]
    assert manifest["evaluation"] == {
        "cycle_id": "ecycle-0001",
        "policy_version": "se-evaluation-policy-v1",
        "template_version": "se.evaluation.report.v1",
        "checklist_version": "se-evaluation-checks-v1",
        "max_revisions": 2,
    }
    assert (run_dir / "targets" / "goal.json").is_file()
    assert (run_dir / "targets" / "proposal-0001-r1.md").is_file()
    assert (run_dir / "evaluations" / "eval-0001" / "decision.json").is_file()
    assert (run_dir / "evaluations" / "eval-0001" / "evaluation.md").is_file()
    assert (run_dir / "acceptances" / "acceptance-0001.json").is_file()
    assert (run_dir / "artifacts" / "CHANGELOG.md").is_file()
    for name in (
        "discussion.md",
        "proposal.md",
        "requirement.md",
        "spec.md",
        "design.md",
        "test.md",
        "task.md",
    ):
        assert (run_dir / "artifacts" / name).is_file(), name
    # spec-doc-contracts §3.1: the proposal carries its fixed sections, and the
    # retired ``Decision Request`` heading (D-060 / G-64) must not reappear.
    proposal = (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8")
    assert proposal.startswith("---\n")
    for field in ("doc_id:", "type:", "version:", "depends_on:", "author_role:"):
        assert field in proposal, field
    for section in ("## Context", "## Proposed Solution", "## ROI", "## 决策依据"):
        assert section in proposal, section
    assert "Decision Request" not in proposal
    spec = (run_dir / "artifacts" / "spec.md").read_text(encoding="utf-8")
    assert "## 1. 接口定义" in spec
    assert "## 3. 边界条件与错误码" in spec
    review = (run_dir / "artifacts" / "review" / "T1.1.md").read_text(encoding="utf-8")
    assert "doc_status: approved" in review
    assert check_refs(run_dir) == []
