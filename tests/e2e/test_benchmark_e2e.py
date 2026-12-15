"""End-to-end tests for internal benchmark tasks and `se benchmark` CLI (D-105 / D-106)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from se.benchmark import (
    default_library_root,
    load_task,
    load_task_library,
    prepare_task,
    score_task,
    snapshot_task,
)

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
SOLUTIONS_DIR = ROOT / "tests" / "fixtures" / "benchmark_solutions"


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(SRC), env.get("PYTHONPATH")) if p)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "se", "benchmark", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _apply_solution(task_id: str, workspace: Path) -> None:
    src_tree = SOLUTIONS_DIR / task_id
    assert src_tree.is_dir(), f"missing reference solution for {task_id}"
    for item in src_tree.rglob("*"):
        if item.is_file() and "__pycache__" not in item.parts:
            rel = item.relative_to(src_tree)
            if rel.name == "pricing_checks.py":
                rel = rel.with_name("test_pricing.py")
            dest = workspace / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, dest)


@pytest.mark.parametrize(
    "task_id",
    [
        "cli-log-filter-bugfix",
        "cli-kv-export-feature",
        "web-api-bookmarks-feature",
        "web-api-rate-limit-bugfix",
        "refactor-csv-normalizer",
        "test-backfill-pricing",
    ],
)
def test_internal_benchmark_task_dual_state_and_source_immutability(
    tmp_path: Path, task_id: str
) -> None:
    task = load_task(default_library_root() / task_id)
    before_hash = snapshot_task(task)["content_hash"]

    ws = tmp_path / task_id
    prep = prepare_task(task, ws)
    assert prep.git_initialized is True
    assert prep.initial_commit
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ws, text=True).strip()
    assert status == ""

    # Untouched initial repository must fail grading probe.
    initial_score = score_task(task, ws)
    assert initial_score.passed is False, f"{task_id} should fail before fix"
    assert initial_score.exit_code != 0

    # Applying the reference solution must pass grading probe.
    _apply_solution(task_id, ws)
    fixed_score = score_task(task, ws)
    assert fixed_score.passed is True, (
        f"{task_id} failed after reference fix:\n{fixed_score.stdout}\n{fixed_score.stderr}"
    )
    assert fixed_score.exit_code == 0
    assert fixed_score.score == 1.0

    # Task source directory must remain completely untouched (zero __pycache__ or mutation).
    reloaded = load_task(default_library_root() / task_id)
    assert snapshot_task(reloaded)["content_hash"] == before_hash
    assert not list((default_library_root() / task_id).rglob("__pycache__"))


def test_se_benchmark_cli_end_to_end(tmp_path: Path) -> None:
    res_list = _run_cli(tmp_path, "list", "--json")
    assert res_list.returncode == 0, res_list.stderr
    rows: list[dict[str, Any]] = json.loads(res_list.stdout)
    assert len(rows) == len(load_task_library()) == 6

    res_val = _run_cli(tmp_path, "validate")
    assert res_val.returncode == 0, res_val.stderr
    val_json = json.loads(res_val.stdout)
    assert val_json["valid"] is True and val_json["count"] == 6

    res_snap = _run_cli(tmp_path, "snapshot", "cli-log-filter-bugfix")
    assert res_snap.returncode == 0, res_snap.stderr
    snap_json = json.loads(res_snap.stdout)
    assert len(snap_json["content_hash"]) == 64

    ws = tmp_path / "cli_ws"
    res_init = _run_cli(tmp_path, "init", "cli-log-filter-bugfix", "--dest", str(ws))
    assert res_init.returncode == 0, res_init.stderr
    init_json = json.loads(res_init.stdout)
    assert init_json["source_snapshot_hash"] == snap_json["content_hash"]

    res_fail = _run_cli(tmp_path, "score", "cli-log-filter-bugfix", "--workspace", str(ws))
    assert res_fail.returncode == 1
    assert json.loads(res_fail.stdout)["passed"] is False

    _apply_solution("cli-log-filter-bugfix", ws)
    res_pass = _run_cli(tmp_path, "score", "cli-log-filter-bugfix", "--workspace", str(ws))
    assert res_pass.returncode == 0, res_pass.stderr
    assert json.loads(res_pass.stdout)["passed"] is True


def test_se_benchmark_cli_blocks_contaminated_and_unavailable_unless_allowed(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "lib"
    src_dir = lib / "contam-task"
    src_dir.mkdir(parents=True)
    (src_dir / "task.yaml").write_text(
        "\n".join(
            [
                'schema_version: "1.0"',
                "id: contam-task",
                'version: "1.0.0"',
                "title: Contaminated task",
                "idea: Contaminated sample",
                "source: {kind: external, origin: public-repo, verified: true}",
                "license: MIT",
                'contamination_risk: {level: contaminated, reason: "Leaked in 2026 corpus"}',
                "availability: contaminated",
                'status_reason: "Excluded from primary scoring due to confirmed leak"',
                "initial_repo: {kind: empty, init_git: false, base_branch: main}",
                "environment: {}",
                "network: {allow_network: false, dependency_policy: preinstalled}",
                'probe: {probe_cmd: ["{python}", "-c", "raise SystemExit(0)"], timeout_s: 10, expected_exit_code: 0}',
                "difficulty: easy",
                "domain: cli",
                "tags: [cli]",
            ]
        ),
        encoding="utf-8",
    )

    assert json.loads(_run_cli(tmp_path, "list", "--root", str(lib), "--json").stdout) == []
    all_rows = json.loads(
        _run_cli(tmp_path, "list", "--root", str(lib), "--include-inactive", "--json").stdout
    )
    assert [r["id"] for r in all_rows] == ["contam-task"]

    ws = tmp_path / "ws"
    blocked = _run_cli(tmp_path, "init", "contam-task", "--root", str(lib), "--dest", str(ws))
    assert blocked.returncode != 0

    allowed = _run_cli(
        tmp_path, "init", "contam-task", "--root", str(lib), "--dest", str(ws), "--allow-inactive"
    )
    assert allowed.returncode == 0, allowed.stderr
    scored = _run_cli(
        tmp_path,
        "score",
        "contam-task",
        "--root",
        str(lib),
        "--workspace",
        str(ws),
        "--allow-inactive",
    )
    assert scored.returncode == 0, scored.stderr
