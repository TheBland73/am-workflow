"""Unit: benchmark protocol, read-only scorer and offline runner (Issue #138)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from se.benchmark import (
    PROTOCOL_VERSION,
    REPORT_VERSION,
    BenchmarkProtocolError,
    BenchmarkReadonlyError,
    load_plan,
    run_benchmark,
    score_run,
)

pytestmark = pytest.mark.unit

_T0 = "2026-12-21T10:00:00Z"
_T5 = "2026-12-21T10:00:05Z"
_T1 = "2026-12-21T10:00:01Z"
_T2 = "2026-12-21T10:00:02Z"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _task(
    task_id: str, *, status: str = "DONE", outcomes: tuple[str, ...] = ("PASS",)
) -> dict[str, Any]:
    return {
        "id": task_id,
        "status": status,
        "attempt": len(outcomes),
        "attempts": [
            {"attempt_no": index + 1, "outcome": outcome, "started_at": _T1, "finished_at": _T2}
            for index, outcome in enumerate(outcomes)
        ],
    }


def _make_run(
    runs_dir: Path,
    run_id: str,
    *,
    idea: str = "build a calculator",
    status: str = "completed",
    sealed: bool = True,
    tasks: list[dict[str, Any]] | None = None,
    logs: dict[str, Any] | None = None,
    evaluation: dict[str, Any] | None = None,
    with_git: bool = False,
) -> Path:
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True)
    _write_json(
        run_dir / "manifest.json",
        {
            "run_id": run_id,
            "created_at": _T0,
            "idea": idea,
            "project_path": str(run_dir / "project"),
            "config": {
                "model": {"provider": "openai", "name": "m1", "max_tokens": 8192},
                "harness": {"default": "claude", "claude_bin": "claude", "claude_args": []},
            },
            "versions": {"se": "0.1.0"},
            "roles": [],
            "sealed_at": _T5 if sealed else None,
        },
    )
    _write_json(
        run_dir / "state.json",
        {
            "run_id": run_id,
            "status": status,
            "tasks": tasks if tasks is not None else [_task("T1")],
            "tickets": [],
            "evaluation": evaluation or {},
        },
    )
    (run_dir / "events.jsonl").write_text("", encoding="utf-8")
    (run_dir / "artifacts").mkdir(exist_ok=True)
    (run_dir / "artifacts" / "proposal.md").write_text("proposal", encoding="utf-8")
    for relative, content in (logs or {}).items():
        path = run_dir / "logs" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            content if isinstance(content, str) else json.dumps(content, ensure_ascii=False),
            encoding="utf-8",
        )
    if with_git:
        project = run_dir / "project"
        project.mkdir()
        (project / "README.md").write_text("demo\n", encoding="utf-8")
        git = [
            "git",
            "-c",
            "user.name=se",
            "-c",
            "user.email=se@invalid",
            "-c",
            "commit.gpgsign=false",
        ]
        subprocess.run(["git", "init", "-b", "main"], cwd=project, check=True, capture_output=True)
        subprocess.run([*git, "add", "-A"], cwd=project, check=True, capture_output=True)
        subprocess.run([*git, "commit", "-m", "init"], cwd=project, check=True, capture_output=True)
    return run_dir


def _write_protocol(
    tmp_path: Path,
    *,
    tasks: list[dict[str, Any]] | None = None,
    configs: list[dict[str, Any]] | None = None,
    repeats: int = 1,
    budget: dict[str, Any] | None = None,
    retry: dict[str, Any] | None = None,
    pricing: dict[str, Any] | None = None,
    select: list[str] | None = None,
) -> tuple[Path, Path]:
    toml = tmp_path / "baseline.toml"
    toml.write_text(
        '[harness]\ndefault = "claude"\nclaude_bin = "claude"\nclaude_args = []\n', encoding="utf-8"
    )
    task_doc: dict[str, Any] = {
        "schema_version": PROTOCOL_VERSION,
        "tasks": tasks
        if tasks is not None
        else [
            {
                "id": "task-one",
                "title": "Task One",
                "idea": "build a calculator",
                "version": "1.0.0",
            },
            {
                "id": "task-two",
                "title": "Task Two",
                "idea": "build a todo list",
                "version": "1.0.0",
            },
        ],
    }
    if select is not None:
        task_doc["select"] = select
    config_doc: dict[str, Any] = {
        "schema_version": PROTOCOL_VERSION,
        "configs": configs
        if configs is not None
        else [{"name": "baseline", "version": "cfg-1", "path": toml.name}],
        "repeats": repeats,
    }
    if budget is not None:
        config_doc["budget"] = budget
    if retry is not None:
        config_doc["retry"] = retry
    if pricing is not None:
        config_doc["pricing"] = pricing
    tasks_path = tmp_path / "tasks.json"
    configs_path = tmp_path / "configs.json"
    _write_json(tasks_path, task_doc)
    _write_json(configs_path, config_doc)
    return tasks_path, configs_path


def _tree_digest(root: Path) -> dict[str, tuple[int, str, int]]:
    result: dict[str, tuple[int, str, int]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            stat = path.stat()
            result[path.relative_to(root).as_posix()] = (
                stat.st_size,
                hashlib.sha256(path.read_bytes()).hexdigest(),
                stat.st_mtime_ns,
            )
    return result


def test_score_run_aggregates_metrics_and_never_writes(tmp_path: Path) -> None:
    run_dir = _make_run(
        tmp_path / "runs",
        "20261221T100000000000Z-aaaaaaaa",
        tasks=[_task("T1", outcomes=("FAIL_GATE", "PASS")), _task("T2")],
        logs={"T1-a1/result.json": {"usage": {"input_tokens": 1000, "output_tokens": 500}}},
        evaluation={"human_decision_ids": ["hd-0001"], "waiting_human": None},
        with_git=True,
    )
    _write_json(run_dir / "control" / "done" / "cmd.json", {"type": "resume"})
    _write_json(run_dir / "evaluations" / "eval-0001" / "human-decisions" / "hd-0001.json", {})
    before = _tree_digest(run_dir)

    metrics = score_run(run_dir, pricing={"input_per_million": 2.0, "output_per_million": 4.0})

    assert _tree_digest(run_dir) == before
    assert metrics["hard_result"] == "pass"
    assert metrics["failure_class"] == "none"
    assert metrics["task_completion_rate"] == 1.0
    assert metrics["gate_pass_rate"] == 0.666667
    assert metrics["rework_rate"] == 0.5
    assert metrics["human_intervention"] is True
    assert metrics["duration_s"] == 5.0
    assert metrics["total_tokens"] == 1500
    assert metrics["cost_usd"] == 0.004


def test_failure_classification_uses_attempts_and_status(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    contract = _make_run(
        runs,
        "fail-contract",
        status="needs_human",
        sealed=False,
        tasks=[_task("T1", status="NEEDS_HUMAN", outcomes=("FAIL_CONTRACT",))],
    )
    assert score_run(contract)["failure_class"] == "contract_failed"
    assert score_run(contract)["hard_result"] == "fail"

    human = _make_run(
        runs,
        "fail-human",
        status="needs_human",
        sealed=False,
        tasks=[_task("P-EVALUATION", status="NEEDS_HUMAN", outcomes=("NEEDS_HUMAN",))],
    )
    assert score_run(human)["failure_class"] == "needs_human"

    gate = _make_run(
        runs,
        "fail-gate",
        status="needs_human",
        sealed=False,
        tasks=[_task("T1", status="NEEDS_HUMAN", outcomes=("FAIL_GATE",))],
    )
    assert score_run(gate)["failure_class"] == "gate_failed"

    pending = _make_run(
        runs,
        "fail-pending",
        status="running",
        sealed=False,
        tasks=[_task("T1", status="RUNNING", outcomes=())],
    )
    assert score_run(pending)["failure_class"] == "not_completed"


def test_load_plan_validation_and_selection(tmp_path: Path) -> None:
    tasks_path, configs_path = _write_protocol(
        tmp_path,
        select=["task-two"],
        repeats=2,
        budget={"max_runs": 5, "max_seconds_per_run": 10, "max_total_tokens": 1000},
        retry={"max_retries": 1, "on_failure": ["runner_error"]},
        pricing={"input_per_million": 1, "output_per_million": 2},
    )
    tasks, configs, public, repeats, budget, retry, pricing, export, paths = load_plan(
        tasks_path, configs_path
    )
    assert [task["id"] for task in tasks] == ["task-two"]
    assert configs[0][0] == "baseline"
    assert configs[0][1] == "cfg-1"
    assert public[0]["model"] == "anthropic"
    assert public[0]["harness"] == "claude"
    assert len(public[0]["config_hash"]) == 64
    assert repeats == 2
    assert budget["max_runs"] == 5
    assert budget["max_seconds_per_run"] == 10.0
    assert "max_total_tokens" not in budget
    assert retry["max_retries"] == 1
    assert pricing["input_per_million"] == 1.0
    assert export == ["json", "markdown"]
    assert paths == (tasks_path.resolve(), configs_path.resolve())

    bad_config = tmp_path / "bad-configs.json"
    _write_json(
        bad_config,
        {
            "schema_version": PROTOCOL_VERSION,
            "configs": [{"name": "baseline", "version": "1", "path": "missing.toml"}],
        },
    )
    with pytest.raises(BenchmarkProtocolError, match="不存在"):
        load_plan(tasks_path, bad_config)

    duplicate_tasks = tmp_path / "duplicate-tasks.json"
    _write_json(
        duplicate_tasks,
        {
            "schema_version": PROTOCOL_VERSION,
            "tasks": [
                {"id": "dup", "title": "A", "idea": "a", "version": "1"},
                {"id": "dup", "title": "B", "idea": "b", "version": "1"},
            ],
        },
    )
    with pytest.raises(BenchmarkProtocolError, match="唯一"):
        load_plan(duplicate_tasks, configs_path)

    tasks_path2, configs_path2 = _write_protocol(tmp_path)
    _write_json(
        configs_path2,
        {
            "schema_version": PROTOCOL_VERSION,
            "configs": [{"name": "baseline", "version": "1", "path": "baseline.toml"}],
            "retry": {"max_retries": 1, "on_failure": ["not-a-class"]},
        },
    )
    with pytest.raises(BenchmarkProtocolError, match="未知分类"):
        load_plan(tasks_path2, configs_path2)


def _fake_runner(counter: list[int], *, fail_first: bool = False, tag: str = "a"):
    def run(task: Any, config: Any, runs_dir: Path) -> Path:
        counter[0] += 1
        attempt = counter[0]
        run_id = f"20261221T10000{attempt}000000Z-{tag}{attempt:07x}"
        failed = fail_first and attempt == 1
        return _make_run(
            runs_dir,
            run_id,
            idea=task["idea"],
            status="needs_human" if failed else "completed",
            sealed=not failed,
            tasks=(
                [_task("T1", status="NEEDS_HUMAN", outcomes=("FAIL_GATE",))]
                if failed
                else [_task("T1")]
            ),
            logs={"T1-a1/result.json": {"usage": {"input_tokens": 100, "output_tokens": 50}}},
        )

    return run


def test_runner_stable_comparison_and_readonly(tmp_path: Path) -> None:
    tasks_path, configs_path = _write_protocol(tmp_path, repeats=2)
    out_one, out_two = tmp_path / "out-one", tmp_path / "out-two"
    existing = out_one / "runs" / "preexisting"
    _write_json(existing / "manifest.json", {"run_id": "preexisting", "sealed_at": _T5})
    before = _tree_digest(existing)

    first = run_benchmark(tasks_path, configs_path, out_one, run_fn=_fake_runner([0], tag="a"))
    second = run_benchmark(tasks_path, configs_path, out_two, run_fn=_fake_runner([0], tag="b"))

    assert _tree_digest(existing) == before
    assert first["readonly"]["unchanged"] is True
    assert first["readonly"]["inputs_unchanged"] is True
    assert first["schema_version"] == REPORT_VERSION
    assert (out_one / "report.json").is_file()
    assert (out_one / "report.md").is_file()
    assert first["summary"]["runs_executed"] == 4
    assert first["summary"]["runs_succeeded"] == 4
    assert first["summary"]["total_tokens"] == 600
    assert first["stable"]["signature"] == second["stable"]["signature"]
    assert first["runs"][0]["run_id"] != second["runs"][0]["run_id"]
    rows = first["stable"]["results"]
    repeats = [row for row in rows if row["task_id"] == "task-one" and row["config"] == "baseline"]
    assert len(repeats) == 2
    assert {key: value for key, value in repeats[0].items() if key != "repeat"} == {
        key: value for key, value in repeats[1].items() if key != "repeat"
    }


def test_runner_retry_and_budget_skip(tmp_path: Path) -> None:
    tasks_path, configs_path = _write_protocol(
        tmp_path,
        tasks=[
            {"id": "task-one", "title": "Task One", "idea": "build a calculator", "version": "1"}
        ],
        repeats=1,
        retry={"max_retries": 2, "on_failure": ["gate_failed"]},
    )
    report = run_benchmark(
        tasks_path, configs_path, tmp_path / "retry-out", run_fn=_fake_runner([0], fail_first=True)
    )
    assert report["summary"]["retries"] == 1
    assert report["summary"]["runs_executed"] == 1
    assert report["summary"]["runs_succeeded"] == 1
    assert report["summary"]["failure_categories"] == {"none": 1}
    assert [row["failure_class"] for row in report["runs"]] == ["gate_failed", "none"]
    assert [row["attempt"] for row in report["runs"]] == [1, 2]

    tasks_path, configs_path = _write_protocol(
        tmp_path,
        tasks=[
            {"id": "task-one", "title": "Task One", "idea": "build a calculator", "version": "1"}
        ],
        repeats=2,
        budget={"max_runs": 1},
    )
    skipped = run_benchmark(
        tasks_path, configs_path, tmp_path / "skip-out", run_fn=_fake_runner([0])
    )
    assert skipped["summary"]["runs_executed"] == 1
    assert skipped["summary"]["runs_skipped"] == 1
    assert skipped["skipped"][0]["reason"] == "max_runs"


def test_runner_rejects_changed_existing_run(tmp_path: Path) -> None:
    tasks_path, configs_path = _write_protocol(
        tmp_path, tasks=[{"id": "task-one", "title": "Task One", "idea": "idea", "version": "1"}]
    )
    out = tmp_path / "out"
    existing = out / "runs" / "preexisting"
    _write_json(existing / "manifest.json", {"run_id": "preexisting"})

    def mutating_runner(task: Any, config: Any, runs_dir: Path) -> Path:
        (runs_dir / "preexisting" / "manifest.json").write_text(
            '{"changed": true}', encoding="utf-8"
        )
        return _make_run(runs_dir, "20261221T100000000000Z-bbbbbbbb")

    with pytest.raises(BenchmarkReadonlyError):
        run_benchmark(tasks_path, configs_path, out, run_fn=mutating_runner)
