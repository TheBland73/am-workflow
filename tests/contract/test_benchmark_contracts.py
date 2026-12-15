"""Contract tests for internal benchmark library, isolation, and non-hardcoding (D-105 / D-106)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from se.benchmark import default_library_root, load_task_library, snapshot_task

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TASKS = {
    "cli-log-filter-bugfix",
    "cli-kv-export-feature",
    "web-api-bookmarks-feature",
    "web-api-rate-limit-bugfix",
    "refactor-csv-normalizer",
    "test-backfill-pricing",
}


def test_internal_library_layout_and_manifest_contracts() -> None:
    lib_root = default_library_root()
    assert lib_root == ROOT / "benchmarks" / "internal"
    assert lib_root.is_dir()

    tasks = load_task_library(include_inactive=True)
    assert set(tasks) == EXPECTED_TASKS
    assert 5 <= len(tasks) <= 10

    domains = {t.domain for t in tasks.values()}
    tags = {tag for t in tasks.values() for tag in t.tags}
    assert {"cli", "web-api", "data-processing", "testing"}.issubset(domains)
    assert {"bugfix", "feature", "refactor", "test-backfill"}.issubset(tags)

    for task in tasks.values():
        assert task.schema_version == "1.0"
        assert task.availability == "active"
        assert task.adapter == "internal"
        assert task.source["kind"] == "internal"
        assert task.source["verified"] is True
        assert task.license
        assert task.contamination_risk["level"] == "none"
        assert task.network["allow_network"] is False
        assert task.network["dependency_policy"] == "offline"
        assert task.environment["packages"] == ()
        snap = snapshot_task(task)
        assert re.fullmatch(r"[0-9a-f]{64}", snap["content_hash"]) is not None


def test_core_source_never_hardcodes_external_benchmark_suite_names() -> None:
    forbidden = ("swe-bench", "swebench", "humaneval", "human_eval", "mbpp")
    for rel in ("src/se/benchmark/__init__.py", "src/se/cli/__init__.py"):
        text = (ROOT / rel).read_text(encoding="utf-8").lower()
        for name in forbidden:
            assert name not in text, f"{rel} must not hardcode external suite {name!r}"


def test_benchmark_docs_and_context_registration_present() -> None:
    spec = (ROOT / "docs" / "spec-benchmark-tasks.md").read_text(encoding="utf-8")
    for required in (
        "benchmark-task.v1",
        "SWE-bench Verified",
        "BenchmarkAdapter",
        "unavailable",
        "contaminated",
        "source.verified",
    ):
        assert required in spec
    ctx = (ROOT / "docs" / "CONTEXT.md").read_text(encoding="utf-8")
    assert "`src/se/benchmark/`" in ctx
    assert "`benchmarks/internal/`" in ctx
