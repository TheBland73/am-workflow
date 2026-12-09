"""基准资产：实测写入 history、样本下限、超容差与 artifact 体积。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "bench_check_under_test", TOOLS / "bench_check.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_metric(root: Path, **overrides) -> Path:
    metric = {
        "schema_version": 1,
        "metric": "fast",
        "unit": "ms",
        "direction": "lower_is_better",
        "tolerance_pct": 1000,
        "measure": "wall_time",
        "cwd": ".",
        "command": [sys.executable, "-c", "pass"],
        "timeout_s": 60,
        "baseline": {"p50": None, "p95": None, "commit": "", "measured_at": ""},
        "history": [],
    }
    metric.update(overrides)
    directory = root / "specs" / "benchmarks"
    directory.mkdir(parents=True)
    path = directory / f"{metric['metric']}.json"
    path.write_text(json.dumps(metric, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_measure_accept_then_check(tmp_path: Path) -> None:
    module = load_tool()
    write_metric(tmp_path)
    assert module.main(["--measure", "--accept", "--root", str(tmp_path)]) == 0
    data = json.loads((tmp_path / "specs" / "benchmarks" / "fast.json").read_text(encoding="utf-8"))
    assert len(data["history"]) == 1
    assert len(data["history"][0]["samples"]) == 3
    assert data["baseline"]["p50"] is not None
    assert module.main(["--check", "--root", str(tmp_path)]) == 0


def test_check_detects_regression(tmp_path: Path) -> None:
    module = load_tool()
    write_metric(
        tmp_path,
        tolerance_pct=10,
        baseline={"p50": 100, "p95": 120, "commit": "abc", "measured_at": "2026-12-01"},
        history=[{
            "commit": "abc", "p50": 160, "p95": 170, "measured_at": "2026-12-09",
            "samples": [150, 160, 170],
        }],
    )
    problems = module.check(module.load_metrics(tmp_path)[0])
    assert any("超过基线上限" in item for item in problems)


def test_check_requires_three_samples(tmp_path: Path) -> None:
    module = load_tool()
    write_metric(
        tmp_path,
        baseline={"p50": 100, "p95": 120, "commit": "abc", "measured_at": "2026-12-01"},
        history=[{
            "commit": "abc", "p50": 100, "p95": 100, "measured_at": "2026-12-09",
            "samples": [100],
        }],
    )
    problems = module.check(module.load_metrics(tmp_path)[0])
    assert any("至少 3" in item for item in problems)


def test_artifact_size_measure(tmp_path: Path) -> None:
    module = load_tool()
    (tmp_path / "frontend" / "dist" / "assets").mkdir(parents=True)
    bundle = tmp_path / "frontend" / "dist" / "assets" / "index-abc.js"
    bundle.write_bytes(b"x" * 123)
    write_metric(
        tmp_path,
        metric="bundle",
        measure="artifact_size",
        unit="bytes",
        cwd="frontend",
        command=[sys.executable, "-c", "pass"],
        glob="dist/assets/index-*.js",
    )
    metrics, problems = module.load_metrics(tmp_path)
    assert problems == []
    assert module.measure_once(tmp_path, metrics["bundle"]) == 123.0
