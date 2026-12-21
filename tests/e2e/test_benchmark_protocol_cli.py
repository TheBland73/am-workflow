"""e2e: ``se benchmark run`` executes an offline protocol and exports metrics (Issue #138)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from se.benchmark import PROTOCOL_VERSION, REPORT_VERSION

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

_FAKE_HARNESS = """
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
manifest = json.loads((Path(request["run_dir"]) / "manifest.json").read_text(encoding="utf-8"))
if "FAIL" in str(manifest.get("idea", "")).upper():
    sys.exit(1)
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "fake benchmark harness",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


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


def test_cli_benchmark_run_reports_metrics_and_preserves_existing_runs(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    script = work / "fake_harness.py"
    script.write_text(_FAKE_HARNESS, encoding="utf-8")
    (work / "baseline.toml").write_text(
        "\n".join(
            [
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    tasks = work / "tasks.json"
    _write_json(
        tasks,
        {
            "schema_version": PROTOCOL_VERSION,
            "tasks": [
                {
                    "id": "task-success",
                    "title": "Success task",
                    "idea": "build a calculator",
                    "version": "1.0.0",
                },
                {
                    "id": "task-fail",
                    "title": "Failure task",
                    "idea": "please FAIL this task",
                    "version": "1.0.0",
                },
            ],
        },
    )
    configs = work / "configs.json"
    _write_json(
        configs,
        {
            "schema_version": PROTOCOL_VERSION,
            "configs": [{"name": "baseline", "version": "cfg-1", "path": "baseline.toml"}],
            "repeats": 2,
        },
    )
    out = tmp_path / "bench-out"
    existing = out / "runs" / "existing-sealed"
    _write_json(
        existing / "manifest.json",
        {"run_id": "existing-sealed", "sealed_at": "2026-12-01T00:00:00Z"},
    )
    _write_json(
        existing / "state.json", {"run_id": "existing-sealed", "status": "completed", "tasks": []}
    )
    (existing / "artifacts").mkdir(parents=True, exist_ok=True)
    (existing / "artifacts" / "proposal.md").write_text("old run", encoding="utf-8")
    before = _tree_digest(existing)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), env.get("PYTHONPATH")) if part)
    env["PYTHONIOENCODING"] = "utf-8"
    for name in ("SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_LIVE", "SE_FAKE_KEY"):
        env.pop(name, None)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "se",
            "benchmark",
            "run",
            "--tasks",
            str(tasks),
            "--configs",
            str(configs),
            "--out",
            str(out),
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "Traceback" not in completed.stderr
    assert Path(completed.stdout.strip()).resolve() == (out / "report.json").resolve()
    report_json = out / "report.json"
    report_md = out / "report.md"
    assert report_json.is_file()
    assert report_md.is_file()

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["schema_version"] == REPORT_VERSION
    summary = report["summary"]
    assert summary["runs_executed"] == 4
    assert summary["runs_succeeded"] == 2
    assert summary["runs_failed"] == 2
    assert summary["failure_categories"] == {"contract_failed": 2, "none": 2}
    assert summary["total_tokens"] == 0
    assert summary["total_cost_usd"] == 0.0
    assert report["readonly"]["unchanged"] is True
    assert report["readonly"]["inputs_unchanged"] is True

    config_snapshot = report["protocol"]["configs"][0]
    assert config_snapshot["name"] == "baseline"
    assert config_snapshot["version"] == "cfg-1"
    assert len(config_snapshot["config_hash"]) == 64
    assert config_snapshot["model"] == "anthropic"
    assert config_snapshot["harness"] == "claude"

    runs = report["runs"]
    assert {row["hard_result"] for row in runs if row["task_id"] == "task-success"} == {"pass"}
    assert {row["hard_result"] for row in runs if row["task_id"] == "task-fail"} == {"fail"}

    assert _tree_digest(existing) == before
    new_runs = [
        path
        for path in (out / "runs").iterdir()
        if path.is_dir() and path.name != "existing-sealed"
    ]
    assert len(new_runs) == 4
    for run_dir in new_runs:
        assert (run_dir / "manifest.json").is_file()
        assert (run_dir / "state.json").is_file()

    markdown = report_md.read_text(encoding="utf-8")
    for token in (
        "SE 基准评测报告",
        "每条任务结果",
        "失败分类",
        "只读校验",
        "边界",
    ):
        assert token in markdown

    rows = report["stable"]["results"]
    for task_id in ("task-success", "task-fail"):
        group = [row for row in rows if row["task_id"] == task_id and row["config"] == "baseline"]
        assert len(group) == 2
        assert {key: value for key, value in group[0].items() if key != "repeat"} == {
            key: value for key, value in group[1].items() if key != "repeat"
        }
    assert len(report["stable"]["signature"]) == 64
