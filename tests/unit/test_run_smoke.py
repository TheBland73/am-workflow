"""单测：``se run`` 走最小完整链路——建 run、冻结 graph、标 completed（工单 8；D-015 / D-021 / D-043 / D-090）。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

import se
from se.changelog import ChangelogWriter
from se.cli import main
from se.config import load_config
from se.evaluation import content_hash, validate_record
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit

STATE_KEYS = set(
    "run_id seq status project_path graph_ref config versions "
    "tasks tickets running queue quarantine evaluation".split()
)
REQUIRED_FILES = ("manifest.json", "state.json", "events.jsonl", "graph.json")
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
PASS_CHAIN_EVALUATIONS = {
    "goal_snapshot_frozen": 1,
    "evaluation_round_started": 1,
    "evaluation_review_completed": 3,
    "evaluation_decision_recorded": 1,
    "evaluation_acceptance_recorded": 1,
}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _doc_version(text: str) -> str:
    """D-069: SHA-256 of the full text minus the ``version`` line, first 8 chars."""
    lines = [line.rstrip() for line in text.splitlines() if not line.startswith("version:")]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:8]


def test_run_completes_the_minimal_flow(tmp_path: Path, fake_harness_toml) -> None:
    runs_dir = tmp_path / "runs"
    config_path = tmp_path / "se.toml"
    config_path.write_text(fake_harness_toml(tmp_path / "harness") + "\n", encoding="utf-8")

    run_dir = se.run("build a calculator", config=load_config(config_path), runs_dir=runs_dir)

    assert run_dir.parent == runs_dir
    for name in REQUIRED_FILES:
        assert (run_dir / name).is_file(), name
    # spec-ui layout.json is owned by the local page server, never by the orchestrator.
    assert not (run_dir / "layout.json").exists()

    state = _read_json(run_dir / "state.json")
    assert set(state) == STATE_KEYS
    assert state["run_id"] == run_dir.name
    assert state["seq"] >= 2
    assert state["status"] == "completed"
    # §4.1: state.tasks[] is the runtime view of the frozen planning tasks plus
    # the sealed coding task (15c).
    assert [task["id"] for task in state["tasks"]] == [*PLANNING_IDS, "T1.1"]
    assert all(task["status"] == "DONE" for task in state["tasks"])
    # spec-orchestrator §4.1: task DONE is derived from the last attempt = PASS.
    for task in state["tasks"]:
        assert task["attempt"] == 1
        assert [attempt["outcome"] for attempt in task["attempts"]] == ["PASS"]
    # Tickets are the persisted execution state, not a second source of truth.
    # #39a: P-DISCUSSION dispatches one real ticket per speech (pm/architect/planner).
    # #45: P-GOAL dispatches one goal ticket and P-EVALUATION three seat reviews.
    # #30: the successful coding attempt dispatches a reviewer ticket after the gate.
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
    reviewer = next(ticket for ticket in state["tickets"] if ticket["role"] == "reviewer")
    assert reviewer["node_id"] == "N_review"
    assert reviewer["executor"] == "direct"
    goal_task = next(task for task in state["tasks"] if task["id"] == "P-GOAL")
    assert goal_task["status"] == "DONE"
    eval_task = next(task for task in state["tasks"] if task["id"] == "P-EVALUATION")
    assert eval_task["status"] == "DONE"
    assert eval_task["evaluation_acceptance_id"] == "acceptance-0001"
    assert not eval_task.get("evaluation_waiting")
    evaluator_tickets = [t for t in state["tickets"] if t["role"] == "evaluator"]
    assert len(evaluator_tickets) == 3
    assert all(t["node_id"] == "N_evaluation" for t in evaluator_tickets)
    evaluation = state["evaluation"]
    assert evaluation["status"] == "accepted"
    assert evaluation["cycle_id"] == "ecycle-0001"
    assert evaluation["current_round"] == 1
    assert evaluation["current_evaluation_id"] == "eval-0001"
    assert evaluation["current_proposal_revision_id"] == "proposal-0001-r1"
    assert evaluation["current_acceptance_id"] == "acceptance-0001"
    assert evaluation["last_decision_id"] == "evaldec-0001"
    assert evaluation["revisions_used"] == 0
    assert evaluation["max_revisions"] == 2
    assert evaluation["waiting_human"] is None
    for key in ("running", "queue", "quarantine"):
        assert state[key] == [], key

    graph = _read_json(run_dir / "graph.json")
    assert set(graph["workflow"]) == {"nodes", "edges", "playbooks"}
    assert graph["workflow"]["nodes"] and graph["workflow"]["edges"]
    assert "coding.v1" in graph["workflow"]["playbooks"]
    review_node = next(node for node in graph["workflow"]["nodes"] if node["id"] == "N_review")
    assert review_node["role"] == "reviewer"
    assert review_node["type"] == "review"
    assert graph["template_frozen_at"]
    # D-043 phase two: the validated task area is sealed.
    assert graph["task_graph_sealed_at"]

    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [event["event"] for event in events][:2] == ["run_started", "template_frozen"]
    frozen = events[1]
    assert frozen["template_frozen_at"] == graph["template_frozen_at"]
    assert frozen["node_count"] == len(graph["workflow"]["nodes"])
    assert frozen["edge_count"] == len(graph["workflow"]["edges"])
    assert frozen["planning_task_ids"] == PLANNING_IDS
    created = [event for event in events if event["event"] == "task_created"]
    assert [event["task_id"] for event in created] == [*PLANNING_IDS, "T1.1"]
    assert all(event["phase"] == "planning" for event in created[: len(PLANNING_IDS)])
    # The dispatch loop records one finished ticket and one PASS attempt per task;
    # #30 adds the reviewer ticket after the coding gate.
    finished = [event for event in events if event["event"] == "ticket_finished"]
    assert [event["task_id"] for event in finished] == expected_tickets
    assert all(event["status"] == "DONE" for event in finished)
    derived = [event for event in events if event["event"] == "outcome_derived"]
    assert [event["outcome"] for event in derived] == ["PASS"] * 15
    eval_derived = [event for event in derived if event["task_id"] == "P-EVALUATION"]
    assert len(eval_derived) == 4
    assert all(event["outcome"] == "PASS" for event in eval_derived)
    for name, count in PASS_CHAIN_EVALUATIONS.items():
        assert len([event for event in events if event["event"] == name]) == count, name
    assert not [event for event in events if event["event"] == "evaluation_author_revised"]
    # spec-ui event 14: phase two emits the task-area seal with its four fields.
    sealed_event = next(event for event in events if event["event"] == "task_graph_sealed")
    assert sealed_event["task_graph_sealed_at"] == graph["task_graph_sealed_at"]
    assert sealed_event["task_count"] == len(graph["tasks"])
    # #10: task.md now yields the sealed coding task area instead of an empty seal.
    assert sealed_event["coding_task_count"] == 1
    assert sealed_event["test_code_task_count"] == 0
    task_item = next(task for task in graph["tasks"] if task["id"] == "T1.1")
    assert task_item["allowed_files"] == ["src/app.py"]
    assert task_item["anchors"] == {"design_section": "1", "test_cases": ["TC-01"]}
    assert task_item["retry_limit"] == 3
    assert [event["event"] for event in events][-2:] == ["run_status_changed", "run_completed"]
    status_event = events[-2]
    assert (status_event["from"], status_event["to"]) == ("running", "completed")
    assert status_event["needs_human_count"] == 0
    completed = events[-1]
    assert completed["task_count"] == len(PLANNING_IDS) + 1
    assert completed["changelog_path"] == "artifacts/CHANGELOG.md"
    assert completed["completed_at"] and completed["sealed"] is True
    # #10 / D-061: every document advances draft→approved→frozen before the seal.
    status_changes = [event for event in events if event["event"] == "doc_status_changed"]
    transitions = {(event["from"], event["to"]) for event in status_changes}
    assert ("draft", "approved") in transitions
    assert ("approved", "frozen") in transitions
    for event in events:
        assert event["run_id"] == run_dir.name
        assert event["seq"] >= 1 and event["ts"]

    manifest = _read_json(run_dir / "manifest.json")
    assert manifest["run_id"] == run_dir.name
    assert manifest["idea"] == "build a calculator"
    assert manifest["versions"] == {"se": se.__version__}
    # spec-infra §1.4: se run seals the run automatically on a terminal status.
    assert isinstance(manifest["sealed_at"], str) and manifest["sealed_at"]
    assert completed["completed_at"] == manifest["sealed_at"]

    # D-068: changelog pair is generated before sealing; the PASSing coding
    # ticket contributes one truth-source line (15c).
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    assert changelog.is_file()
    assert len([line for line in changelog.read_text(encoding="utf-8").splitlines() if line]) == 1
    changelog_md = (run_dir / "artifacts" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [{}]".format(run_dir.name) in changelog_md
    assert "T1.1" in changelog_md
    # The planning ticket chain writes exactly the D-063 document artifacts.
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
    # #45: frozen goal/proposal snapshots, evaluation round records and acceptance.
    goal = _read_json(run_dir / "targets" / "goal.json")
    validate_record("goal_snapshot", goal)
    assert {item["id"] for item in goal["constraints"]} >= {"CON-01"}
    assert {item["id"] for item in goal["decision_criteria"]} >= {"DC-01"}
    snapshot = run_dir / "targets" / "proposal-0001-r1.md"
    assert snapshot.is_file()
    snapshot_hash = content_hash(snapshot.read_text(encoding="utf-8"))
    eval_dir = run_dir / "evaluations" / "eval-0001"
    for name in (
        "plan.json",
        "request.json",
        "input-snapshot.json",
        "decision.json",
        "evaluation.md",
    ):
        assert (eval_dir / name).is_file(), name
    for seat in ("requirement", "feasibility", "delivery"):
        assert (eval_dir / "reviews" / f"{seat}.json").is_file(), seat
    decision = _read_json(eval_dir / "decision.json")
    validate_record("decision", decision)
    assert decision["outcome"] == "pass" and decision["rule_id"] == "R4"
    assert decision["target"]["content_hash"] == snapshot_hash
    acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json")
    validate_record("acceptance_record", acceptance)
    assert acceptance["acceptance_kind"] == "auto"
    assert acceptance["proposal_revision_id"] == "proposal-0001-r1"
    assert acceptance["proposal_hash"] == snapshot_hash
    report = (eval_dir / "evaluation.md").read_text(encoding="utf-8")
    assert report.startswith(
        "report_type: evaluation\nreport_version: se.evaluation.report.v1\n"
        "evaluation_id: eval-0001\n\n# 多智能体评价报告\n"
    )
    manifest_eval = _read_json(run_dir / "manifest.json")["evaluation"]
    assert manifest_eval == {
        "cycle_id": "ecycle-0001",
        "policy_version": "se-evaluation-policy-v1",
        "template_version": "se.evaluation.report.v1",
        "checklist_version": "se-evaluation-checks-v1",
        "max_revisions": 2,
    }
    # spec-doc-contracts §2: every Markdown artifact carries the generic frontmatter.
    for name in (
        "discussion.md",
        "proposal.md",
        "requirement.md",
        "spec.md",
        "design.md",
        "test.md",
        "task.md",
    ):
        text = (run_dir / "artifacts" / name).read_text(encoding="utf-8")
        assert text.startswith("---\n"), name
        assert "doc_status: frozen" in text, name
        for field in (
            "doc_id:",
            "type:",
            "doc_status:",
            "version:",
            "depends_on:",
            "author_role:",
            "created_at:",
        ):
            assert field in text, (name, field)
    # spec-doc-contracts §3: fixed section names, including the D-060 heading.
    proposal = (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8")
    for section in ("## Context", "## Proposed Solution", "## ROI", "## 决策依据"):
        assert section in proposal, section
    assert "Decision Request" not in proposal
    # D-069: version = SHA-256 of the normalized text with the version line removed.
    version = next(line for line in proposal.splitlines() if line.startswith("version: "))
    assert version.removeprefix("version: ").strip() == _doc_version(proposal)
    spec = (run_dir / "artifacts" / "spec.md").read_text(encoding="utf-8")
    for section in ("## 1. 接口定义", "## 2. 业务状态机与规则", "## 3. 边界条件与错误码"):
        assert section in spec, section
    design = (run_dir / "artifacts" / "design.md").read_text(encoding="utf-8")
    for section in ("## 1. 架构总览", "## 2. 模块划分与依赖", "## 3. 核心数据结构"):
        assert section in design, section
    assert "### TC-01" in (run_dir / "artifacts" / "test.md").read_text(encoding="utf-8")
    discussion = (run_dir / "artifacts" / "discussion.md").read_text(encoding="utf-8")
    for section in ("## R1", "### pm-R1", "## open_questions"):
        assert section in discussion, section
    # D-063: no temp artifacts survive an atomic write.
    assert not [path for path in (run_dir / "artifacts").iterdir() if path.name.endswith(".tmp")]


def test_run_snapshots_config_into_manifest_and_state(tmp_path: Path, fake_harness_toml) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        '[run]\nmax_concurrency = 1\n\n[paths]\nruns_dir = "ignored"\n\n'
        + fake_harness_toml(tmp_path / "harness")
        + "\n",
        encoding="utf-8",
    )
    config = load_config(config_path)

    run_dir = se.run("snapshot me", config=config, runs_dir=tmp_path / "runs")

    manifest = _read_json(run_dir / "manifest.json")
    assert manifest["config"]["run"]["max_concurrency"] == 1
    assert manifest["config"]["run"]["attempt_limit"] == 3
    # Explicit runs_dir wins over the value in the config snapshot.
    assert run_dir.parent == tmp_path / "runs"
    assert _read_json(run_dir / "state.json")["config"] == manifest["config"]


def test_orchestrator_creates_the_run_directory_directly(tmp_path: Path) -> None:
    config = load_config(tmp_path / "missing.toml")

    run_dir = Orchestrator(tmp_path / "runs", config=config).start("via orchestrator")

    assert (run_dir / "manifest.json").is_file()
    assert _read_json(run_dir / "manifest.json")["idea"] == "via orchestrator"


def test_cli_run_uses_cwd_default_runs_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_harness_toml,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "se.toml").write_text(
        fake_harness_toml(tmp_path / "harness") + "\n", encoding="utf-8"
    )

    exit_code = main(["run", "--idea", "跑一次"])

    printed = capsys.readouterr().out.strip()
    assert exit_code == 0
    # stdout carries exactly the run-id (no log lines).
    assert printed and "\n" not in printed
    run_dir = tmp_path / "runs" / printed
    assert _read_json(run_dir / "state.json")["status"] == "completed"
    assert (run_dir / "graph.json").is_file()
    assert _read_json(run_dir / "manifest.json")["sealed_at"]
    assert _read_json(run_dir / "manifest.json")["idea"] == "跑一次"


def test_cli_run_honors_se_toml_runs_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_harness_toml,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "se.toml").write_text(
        '[paths]\nruns_dir = "out/runs"\n\n' + fake_harness_toml(tmp_path / "harness") + "\n",
        encoding="utf-8",
    )

    assert main(["run", "--idea", "toml"]) == 0

    run_id = capsys.readouterr().out.strip()
    run_dir = tmp_path / "out" / "runs" / run_id
    assert (run_dir / "manifest.json").is_file()


def test_cli_run_requires_idea(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as raised:
        main(["run"])

    assert raised.value.code == 2
    assert not (tmp_path / "runs").exists()


def test_changelog_skips_unusable_lines(tmp_path: Path) -> None:
    """D-068: a bad line (bad JSON, non-object, bad files_modified, bad UTF-8) is skipped."""
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    lines = [
        b'{"task_id": "T1.1", "commit": "abc1234", "files_modified": '
        b'[{"path": "src/app.py", "change": "created"}]}',
        b"null",
        b"[]",
        b'"x"',
        b'{"task_id": "T2", "files_modified": null}',
        b'{"task_id": "T3", "files_modified": ["src/bad.py"]}',
        b"\xff\xfe",
        b'{"task_id": "T1.2", "commit": "def5678", "files_modified": '
        b'[{"path": "src/other.py", "change": "modified"}]}',
    ]
    (artifacts / "changelog.ndjson").write_bytes(b"\n".join(lines) + b"\n")

    writer = ChangelogWriter(tmp_path)
    out = writer.write("run-bad-lines")

    assert writer.skipped_lines == 6
    text = out.read_text(encoding="utf-8")
    assert "- T1.1（T1.1 · abc1234）" in text
    assert "- T1.2（T1.2 · def5678）" in text
    assert "src/app.py" not in text and "src/other.py" not in text


class _BrokenTaskExecutor:
    """Deterministic planner that writes an invalid ``kind`` into ``task.md``."""

    def __init__(self) -> None:
        self._delegate = PlanningExecutor()

    def run(self, ticket: dict[str, Any], run_dir: Path, *, on_start: Any = None) -> dict[str, Any]:
        outcome = self._delegate.run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] != "P-TASK":
            return dict(outcome)
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        payload["document"] = payload["document"].replace("kind: coding", "kind: bogus")
        result["payload"] = payload
        return dict(outcome, result=result)


def test_failed_run_freezes_approved_docs_and_generates_changelog(tmp_path: Path) -> None:
    """G-61 / spec-infra §1.4: a failed run still seals docs frozen + CHANGELOG.md."""
    runs_dir = tmp_path / "runs"
    orchestrator = Orchestrator(
        runs_dir,
        config=load_config(tmp_path / "missing.toml"),
        versions={"se": "0.0.0"},
        executor=_BrokenTaskExecutor(),
        probe=PlanningExecutor.verify,
    )

    with pytest.raises(ValueError, match="unknown kind"):
        orchestrator.run_to_completion("invalid task.md")

    run_dir = next(runs_dir.iterdir())
    assert _read_json(run_dir / "state.json")["status"] == "failed"
    assert _read_json(run_dir / "manifest.json")["sealed_at"]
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
        assert "doc_status: frozen" in (run_dir / "artifacts" / name).read_text(encoding="utf-8")
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert events[-1]["event"] == "run_failed"
    transitions = {
        (event["from"], event["to"]) for event in events if event["event"] == "doc_status_changed"
    }
    assert ("approved", "frozen") in transitions
