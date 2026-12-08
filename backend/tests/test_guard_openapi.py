"""OpenAPI 快照守卫：差异函数必须点名新增/删除的路径。

只调 `diff_snapshots()`，不启动 FastAPI 应用。
"""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def load_openapi_snapshot():
    spec = importlib.util.spec_from_file_location(
        "openapi_snapshot_under_test", TOOLS / "openapi_snapshot.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_removed_path_is_reported() -> None:
    module = load_openapi_snapshot()
    expected = {"paths": {"/api/a": ["get"], "/api/b": ["post"]}, "path_count": 2}
    actual = {"paths": {"/api/b": ["post"]}, "path_count": 1}
    problems = module.diff_snapshots(expected, actual)
    assert any("/api/a" in item for item in problems)


def test_identical_snapshots_have_no_diff() -> None:
    module = load_openapi_snapshot()
    snapshot = {"paths": {"/api/a": ["get"]}, "path_count": 1}
    assert module.diff_snapshots(snapshot, copy.deepcopy(snapshot)) == []
