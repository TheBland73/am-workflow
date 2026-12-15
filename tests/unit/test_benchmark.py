"""Unit tests for se.benchmark public API (D-105 / D-106)."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from se.benchmark import (
    SCHEMA_VERSION,
    AdapterRegistry,
    BenchmarkAdapter,
    BenchmarkTask,
    InternalBenchmarkAdapter,
    PreparedTask,
    ScoreResult,
    default_library_root,
    default_registry,
    load_task,
    load_task_library,
    prepare_task,
    score_task,
    snapshot_task,
    validate_task_data,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _sample_task(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": "sample-task",
        "version": "1.0.0",
        "title": "Sample task",
        "idea": "Fix add(a, b) to return a + b",
        "source": {"kind": "internal", "origin": "unit-test", "verified": True},
        "license": "MIT",
        "contamination_risk": {"level": "none", "reason": "Synthetic unit test task"},
        "availability": "active",
        "initial_repo": {
            "kind": "inline",
            "files": {"pkg/__init__.py": "", "pkg/app.py": "def add(a, b):\n    return a - b\n"},
            "init_git": True,
            "base_branch": "main",
        },
        "environment": {
            "python": ">=3.13",
            "os": ["linux", "windows"],
            "tools": [],
            "packages": [],
        },
        "network": {"allow_network": False, "dependency_policy": "offline"},
        "probe": {
            "probe_cmd": [sys.executable, "-c", "import pkg.app as a; assert a.add(2, 3) == 5"],
            "timeout_s": 10,
            "expected_exit_code": 0,
        },
        "difficulty": "easy",
        "domain": "library",
        "tags": ["bugfix"],
    }
    data.update(overrides)
    return data


def test_validate_task_data_builds_frozen_task() -> None:
    task = validate_task_data(_sample_task())
    assert isinstance(task, BenchmarkTask)
    assert task.schema_version == "1.0"
    assert task.id == "sample-task"
    assert task.adapter == "internal"
    assert task.initial_repo["files"]["pkg/__init__.py"] == ""
    assert task.tags == ("bugfix",)
    target: Any = task.source
    with pytest.raises(TypeError):
        target["origin"] = "mutated"


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.pop("license"),
        lambda d: d.__setitem__("unknown_field", 1),
        lambda d: d.__setitem__("schema_version", "2.0"),
        lambda d: d.__setitem__("id", "Bad_ID"),
        lambda d: d.__setitem__("availability", "bogus"),
        lambda d: d.__setitem__("difficulty", "extreme"),
        lambda d: d.__setitem__("tags", []),
        lambda d: d["network"].__setitem__("dependency_policy", "open"),
        lambda d: d["probe"].__setitem__("timeout_s", 0),
        lambda d: d["probe"].__setitem__("timeout_s", float("nan")),
        lambda d: d["probe"].__setitem__("timeout_s", True),
        lambda d: d["probe"].__setitem__("expected_exit_code", True),
        lambda d: d["probe"].__setitem__("probe_cmd", ""),
        lambda d: d["initial_repo"].__setitem__("files", []),
        lambda d: d["initial_repo"].__setitem__("files", {"../escape.py": "x"}),
        lambda d: d["initial_repo"].__setitem__("files", {".git/config": "x"}),
        lambda d: d["initial_repo"].__setitem__("files", {"C:rel.py": "x"}),
        lambda d: d["initial_repo"].__setitem__("path", "."),
        lambda d: d.__setitem__("initial_repo", {"kind": "directory"}),
        lambda d: d.__setitem__("metadata", ["not-a-mapping"]),
    ],
)
def test_validate_task_data_rejects_invalid_inputs(mutator: Any) -> None:
    raw = _sample_task()
    mutator(raw)
    with pytest.raises(ValueError):
        validate_task_data(raw)


def test_source_contamination_and_availability_cross_rules() -> None:
    # Unverified source cannot claim contamination_risk.level == "none".
    unverified_none = _sample_task(
        source={"kind": "external", "origin": "mirror", "verified": False},
        contamination_risk={"level": "none", "reason": "claim none"},
    )
    with pytest.raises(ValueError, match="verified=false"):
        validate_task_data(unverified_none)

    # Unverified source with unknown risk is accepted.
    ok_unverified = _sample_task(
        source={"kind": "external", "origin": "mirror", "verified": False},
        license="UNKNOWN",
        contamination_risk={"level": "unknown", "reason": "unverified origin"},
    )
    assert validate_task_data(ok_unverified).license == "UNKNOWN"

    # Non-active requires status_reason.
    with pytest.raises(ValueError):
        validate_task_data(_sample_task(availability="unavailable"))

    # availability=contaminated requires contamination_risk.level == "contaminated".
    with pytest.raises(ValueError):
        validate_task_data(
            _sample_task(
                availability="contaminated",
                status_reason="leaked",
                contamination_risk={"level": "high", "reason": "leaked"},
            )
        )

    # Active task cannot carry contamination_risk.level == "contaminated".
    with pytest.raises(ValueError):
        validate_task_data(
            _sample_task(
                availability="active",
                contamination_risk={"level": "contaminated", "reason": "leaked"},
            )
        )

    contam = validate_task_data(
        _sample_task(
            availability="contaminated",
            status_reason="Confirmed leak in pretraining corpus",
            contamination_risk={"level": "contaminated", "reason": "Published solution"},
        )
    )
    assert contam.availability == "contaminated"


def test_load_task_directory_checks_name_yaml_and_missing(tmp_path: Path) -> None:
    bad_dir = tmp_path / "wrong-name"
    bad_dir.mkdir()
    (bad_dir / "task.yaml").write_text("schema_version: '1.0'\nid: sample-task\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_task(bad_dir)

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "task.yaml").write_text(": [unclosed", encoding="utf-8")
    with pytest.raises(ValueError, match="YAML"):
        load_task(broken)

    with pytest.raises(FileNotFoundError):
        load_task(tmp_path / "missing")


def test_snapshot_task_is_deterministic_and_sensitive() -> None:
    t1 = validate_task_data(_sample_task())
    t2 = validate_task_data(_sample_task())
    s1 = snapshot_task(t1)
    s2 = snapshot_task(t2)
    assert s1 == s2
    assert len(s1["content_hash"]) == 64

    t3 = validate_task_data(_sample_task(version="1.0.1"))
    assert snapshot_task(t3)["content_hash"] != s1["content_hash"]


def test_prepare_and_score_isolation_overwrite_and_inactive_guards(tmp_path: Path) -> None:
    task = validate_task_data(_sample_task())
    ws = tmp_path / "ws"
    prep = prepare_task(task, ws)
    assert isinstance(prep, PreparedTask)
    assert prep.git_initialized is True
    assert prep.initial_commit
    branch = subprocess.check_output(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ws, text=True
    ).strip()
    assert branch == "main"

    # Existing non-empty workspace blocked unless overwrite=True.
    with pytest.raises(FileExistsError):
        prepare_task(task, ws)
    prep2 = prepare_task(task, ws, overwrite=True)
    assert prep2.workspace_dir == ws.resolve()

    # Initial unmodified code fails probe.
    fail_res = score_task(task, ws)
    assert isinstance(fail_res, ScoreResult)
    assert fail_res.passed is False
    assert fail_res.exit_code != 0
    assert fail_res.score == 0.0

    # Fixed code passes probe.
    (ws / "pkg" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    pass_res = score_task(task, ws)
    assert pass_res.passed is True
    assert pass_res.exit_code == 0
    assert pass_res.score == 1.0

    # Inactive tasks are blocked by default and allowed with allow_inactive=True.
    inactive = validate_task_data(
        _sample_task(availability="unavailable", status_reason="missing tool")
    )
    with pytest.raises(ValueError, match="unavailable"):
        prepare_task(inactive, tmp_path / "ws_inact")
    with pytest.raises(ValueError, match="unavailable"):
        score_task(inactive, ws)
    assert prepare_task(inactive, tmp_path / "ws_inact", allow_inactive=True).task_id == inactive.id


def test_prepare_and_score_forbid_mutating_task_source(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    tdir = lib / "cli-log-filter-bugfix"
    shutil.copytree(default_library_root() / "cli-log-filter-bugfix", tdir)
    task = load_task(tdir)
    with pytest.raises(ValueError, match="源目录"):
        prepare_task(task, tdir)
    with pytest.raises(ValueError, match="源目录"):
        prepare_task(task, tdir / "initial_repo")
    with pytest.raises(ValueError, match="源目录"):
        prepare_task(task, lib)
    with pytest.raises(ValueError, match="源目录"):
        score_task(task, tdir / "initial_repo")

    # Probe that mutates task_dir triggers RuntimeError guard.
    mutated_dir = tmp_path / "mut-task"
    (mutated_dir / "initial_repo").mkdir(parents=True)
    (mutated_dir / "initial_repo" / "a.txt").write_text("hi\n", encoding="utf-8")
    (mutated_dir / "probe").mkdir()
    (mutated_dir / "probe" / "grade.py").write_text(
        "import os; from pathlib import Path\n"
        f"Path({str(mutated_dir / 'initial_repo' / 'a.txt')!r}).write_text('hacked', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (mutated_dir / "task.yaml").write_text(
        "\n".join(
            [
                'schema_version: "1.0"',
                "id: mut-task",
                'version: "1.0.0"',
                "title: Mutating probe guard test",
                "idea: Test guard",
                "source: {kind: internal, origin: test, verified: true}",
                "license: MIT",
                "contamination_risk: {level: none, reason: test}",
                "availability: active",
                "initial_repo: {kind: directory, path: initial_repo, init_git: false, base_branch: main}",
                "environment: {}",
                "network: {allow_network: false, dependency_policy: offline}",
                'probe: {probe_cmd: "{python} {probe_dir}/grade.py", assets_dir: probe, timeout_s: 10, expected_exit_code: 0}',
                "difficulty: easy",
                "domain: cli",
                "tags: [test]",
            ]
        ),
        encoding="utf-8",
    )
    mut_task = load_task(mutated_dir)
    ws = tmp_path / "mut_ws"
    prepare_task(mut_task, ws)
    with pytest.raises(RuntimeError, match="被修改"):
        score_task(mut_task, ws)


def test_load_task_library_filters_inactive_by_default(tmp_path: Path) -> None:
    t1 = tmp_path / "task-one"
    t1.mkdir()
    (t1 / "task.yaml").write_text(
        "\n".join(
            [
                'schema_version: "1.0"',
                "id: task-one",
                'version: "1.0.0"',
                "title: Active task",
                "idea: Active",
                "source: {kind: internal, origin: test, verified: true}",
                "license: MIT",
                "contamination_risk: {level: none, reason: test}",
                "availability: active",
                "initial_repo: {kind: empty, init_git: false, base_branch: main}",
                "environment: {}",
                "network: {allow_network: false, dependency_policy: offline}",
                'probe: {probe_cmd: "echo ok", timeout_s: 5, expected_exit_code: 0}',
                "difficulty: easy",
                "domain: cli",
                "tags: [test]",
            ]
        ),
        encoding="utf-8",
    )
    t2 = tmp_path / "task-two"
    t2.mkdir()
    (t2 / "task.yaml").write_text(
        (t1 / "task.yaml")
        .read_text(encoding="utf-8")
        .replace("task-one", "task-two")
        .replace("availability: active", "availability: deprecated\nstatus_reason: retired"),
        encoding="utf-8",
    )
    active_only = load_task_library(tmp_path)
    assert list(active_only) == ["task-one"]
    all_tasks = load_task_library(tmp_path, include_inactive=True)
    assert list(all_tasks) == ["task-one", "task-two"]


def test_adapter_registry_and_external_jsonl_example(tmp_path: Path) -> None:
    reg = default_registry()
    assert reg.names() == ("internal",)
    assert isinstance(reg.get("internal"), InternalBenchmarkAdapter)
    with pytest.raises(ValueError, match="非法基准任务 id"):
        reg.get("internal").load_task("../outside")
    with pytest.raises(KeyError):
        reg.get("missing")

    # Dynamically load example external JSONL adapter and plug into AdapterRegistry.
    mod_path = ROOT / "examples" / "benchmark-external-adapter" / "jsonl_adapter.py"
    spec = importlib.util.spec_from_file_location("jsonl_adapter_example", mod_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    jsonl_file = ROOT / "examples" / "benchmark-external-adapter" / "sample_tasks.jsonl"
    ext_adapter = mod.JsonlExternalAdapter(jsonl_file)
    assert isinstance(ext_adapter, BenchmarkAdapter)

    reg.register(ext_adapter)
    assert reg.names() == ("internal", "jsonl-external")
    with pytest.raises(ValueError, match="已注册"):
        reg.register(ext_adapter)

    active = ext_adapter.list_tasks()
    assert [t.id for t in active] == ["ext-math-add-001"]
    assert active[0].license == "BSD-3-Clause"
    assert active[0].contamination_risk["level"] == "high"

    all_ext = ext_adapter.list_tasks(include_inactive=True)
    assert [t.id for t in all_ext] == ["ext-math-add-001", "ext-unverified-002"]
    assert all_ext[1].source["verified"] is False
    assert all_ext[1].license == "UNKNOWN"
    assert all_ext[1].availability == "unavailable"

    ws = tmp_path / "ext_ws"
    ext_adapter.prepare_workspace(active[0], ws)
    assert ext_adapter.score(active[0], ws).passed is False
    (ws / "math_mod.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    assert ext_adapter.score(active[0], ws).passed is True

    empty_reg = AdapterRegistry()
    bad_adapter: Any = type("Bad", (), {"name": "  "})()
    with pytest.raises(ValueError):
        empty_reg.register(bad_adapter)
