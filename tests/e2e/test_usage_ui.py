"""157e: the UI usage/cost panel source and built bundle (read-only)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.e2e

UI_DIR = Path(__file__).resolve().parents[2] / "src" / "ui"
USAGE_MODULE_DIR = UI_DIR / "src" / "modules" / "usage"
USAGE_SOURCES = (
    USAGE_MODULE_DIR / "manifest.ts",
    USAGE_MODULE_DIR / "model.ts",
    USAGE_MODULE_DIR / "UsageView.tsx",
    USAGE_MODULE_DIR / "usage.css",
)
SERVER_TS = UI_DIR / "server" / "index.ts"
RUN_ACCESS_TS = UI_DIR / "server" / "run-access.ts"
RUN_PATHS_TS = UI_DIR / "src" / "core" / "run" / "paths.ts"
MODULES_INDEX_TS = UI_DIR / "src" / "modules" / "index.ts"
USAGE_JS = UI_DIR / "src" / "usage.js"


def _usage_module_source() -> str:
    """The live panel is a module in the current workbench, not the legacy main.tsx shell."""
    missing = [str(path) for path in USAGE_SOURCES if not path.is_file()]
    assert not missing, f"usage 模块文件缺失：{missing}"
    return "\n".join(path.read_text(encoding="utf-8") for path in USAGE_SOURCES)


def _built_assets() -> list[Path]:
    """The modular workbench lazy-loads each tab, so scan every built JS chunk."""
    assets = sorted((UI_DIR / "dist" / "assets").glob("*.js"))
    if not assets:
        pytest.fail("missing src/ui/dist; run `npm --prefix src/ui run build` first")
    return assets


def test_ui_source_contains_the_usage_cost_panel_contract() -> None:
    source = _usage_module_source()
    for needle in (
        "usage.json",
        "readJson",
        "cache_read",
        "cache_write",
        "cost_usd",
        "cost_complete",
        "requests",
        "tool_calls",
        "records",
        "reported",
        "unavailable",
        "degraded",
        "retention",
        "expires_at",
        "by_executor",
        "by_ticket",
        "未上报",
        "不完整",
        "无 usage 记录",
    ):
        assert needle in source, f"usage 模块缺少 UI 用量面板关键字段：{needle}"
    # The current React workbench is mounted through the module registry; main.tsx stays the shell entry.
    modules_index = MODULES_INDEX_TS.read_text(encoding="utf-8")
    assert 'from "./usage/manifest"' in modules_index
    assert "usageModule" in modules_index[modules_index.index("workbenchRunModules") :]
    assert "/data/usage.json" not in _usage_module_source(), (
        "新模块应走 HttpRunDataPort 的已验证 API 信封，而不是旧单文件 /data 路由"
    )


def test_ui_server_allows_usage_sidecars() -> None:
    """Both servers share one whitelist; usage sidecars are read-only published data."""
    run_access = RUN_ACCESS_TS.read_text(encoding="utf-8")
    start = run_access.index("const DATA_FILES")
    block = run_access[start : start + 500]
    assert "'usage.json'" in block
    assert "'usage.jsonl'" in block
    server = SERVER_TS.read_text(encoding="utf-8")
    assert 'from "./run-access.ts"' in server
    assert "DATA_FILES" in server
    assert "const DATA_FILES" not in server, "页面服务不应保留私有白名单副本"
    # The browser-side run data whitelist must accept the same two files.
    paths = RUN_PATHS_TS.read_text(encoding="utf-8")
    top_files = paths[paths.index("RUN_DATA_TOP_FILES") : paths.index("RUN_DATA_DIRECTORIES")]
    assert '"usage.json"' in top_files
    assert '"usage.jsonl"' in top_files


def test_built_bundle_contains_the_usage_panel() -> None:
    assets = _built_assets()
    bundle = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in assets)
    assert "usage.json" in bundle
    assert "用量与成本" in bundle
    assert "无 usage 记录" in bundle
    assert "cache_read" in bundle
    assert "cost_complete" in bundle
    assert "未上报" in bundle
    assert "不完整" in bundle


def test_ui_guards_usage_shape_and_has_an_error_boundary() -> None:
    """QA B2: a valid-JSON-but-malformed usage.json must degrade, not throw."""
    source = _usage_module_source()
    assert USAGE_JS.is_file()
    for needle in ("isUsageSummary", "usageLoadState", "UsageBoundary", "已降级显示"):
        assert needle in source, f"usage 模块缺少形状守卫/ErrorBoundary 标记：{needle}"
    guard = USAGE_JS.read_text(encoding="utf-8")
    assert "usageLoadState" in guard and "isUsageSummary" in guard


def _valid_summary() -> dict[str, Any]:
    tokens = {"input": 100, "output": 20, "cache_read": 5, "cache_write": 0, "total": 125}
    bucket = {
        "records": 1,
        "reported": 1,
        "unavailable": 0,
        "tokens": tokens,
        "cost_usd": 0.012345,
        "cost_known_records": 1,
        "cost_complete": True,
        "requests": 2,
        "requests_known_records": 1,
        "tool_calls": {"total": 3, "errors": 1, "by_name": {"bash": 1, "read": 2}},
        "tool_calls_known_records": 1,
        "duration_ms": 1234,
    }
    row = {
        "ticket": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt": 1,
        "node": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
        "harness": "pi",
        "reporter": "pi",
        "status": "reported",
        "model": "deepseek-flash",
        "tokens": dict(tokens),
        "cost_usd": 0.012345,
        "cost_source": "reported",
        "requests": 2,
        "tool_calls": 3,
        "tool_call_errors": 1,
        "duration_ms": 1234,
        "error_code": None,
        "recorded_at": "2026-12-18T00:00:00Z",
    }
    return {
        "schema_version": "usage-summary/1",
        "run_id": "r",
        "generated_at": "2026-12-18T00:00:00Z",
        "records": 1,
        "reported_records": 1,
        "unavailable_records": 0,
        "totals": bucket,
        "by_executor": {"cli": bucket},
        "by_harness": {"pi": bucket},
        "by_model": {"deepseek-flash": bucket},
        "by_ticket": [row],
        "degraded": [],
        "retention": {"days": 30, "expires_at": "2027-01-17T00:00:00Z"},
    }


def test_usage_shape_guard_rejects_malformed_but_valid_json(tmp_path: Path) -> None:
    """Executable guard check (Node imports the same plain-JS module the UI uses)."""
    node = shutil.which("node")
    if node is None:
        pytest.fail("node executable is required for the usage guard e2e")
    valid = _valid_summary()
    bad_missing_totals = dict(valid)
    bad_missing_totals.pop("totals")
    bad_wrong_tokens = json.loads(json.dumps(valid))
    bad_wrong_tokens["totals"]["tokens"]["input"] = "100"
    bad_missing_retention = dict(valid)
    bad_missing_retention.pop("retention")
    bad_by_ticket = dict(valid)
    bad_by_ticket["by_ticket"] = [{"ticket": 1}]
    bad_cost_type = json.loads(json.dumps(valid))
    bad_cost_type["totals"]["cost_usd"] = "0.01"

    def mutated() -> dict[str, Any]:
        return json.loads(json.dumps(valid))

    future_version = mutated()
    future_version["schema_version"] = "usage-summary/2"
    missing_version = mutated()
    missing_version.pop("schema_version")
    bad_tokens_total = mutated()
    bad_tokens_total["totals"]["tokens"]["total"] = 126
    missing_cost_known = mutated()
    missing_cost_known["totals"].pop("cost_known_records")
    bad_cost_known = mutated()
    bad_cost_known["totals"]["cost_known_records"] = 0
    bad_complete_flag = mutated()
    bad_complete_flag["totals"]["cost_complete"] = False
    bad_record_counts = mutated()
    bad_record_counts["totals"]["reported"] = 0
    bad_requests_known = mutated()
    bad_requests_known["totals"]["requests_known_records"] = 2
    bad_tool_name_sum = mutated()
    bad_tool_name_sum["totals"]["tool_calls"]["by_name"]["bash"] = 2
    bad_group_partition = mutated()
    bad_group_partition["by_executor"]["direct"] = json.loads(
        json.dumps(bad_group_partition["by_executor"]["cli"])
    )
    bad_ticket_count = mutated()
    bad_ticket_count["by_ticket"].append(json.loads(json.dumps(bad_ticket_count["by_ticket"][0])))
    bad_degraded = mutated()
    bad_degraded["degraded"] = ["ghost"]
    bad_retention_days = mutated()
    bad_retention_days["retention"]["days"] = 0
    cases = {
        "valid": valid,
        "empty": {},
        "todo_only": {"schema_version": "usage-summary/1", "run_id": "r", "records": 1},
        "null": None,
        "string": "usage",
        "missing_totals": bad_missing_totals,
        "wrong_tokens": bad_wrong_tokens,
        "missing_retention": bad_missing_retention,
        "bad_by_ticket": bad_by_ticket,
        "bad_cost_type": bad_cost_type,
        "future_version": future_version,
        "missing_version": missing_version,
        "bad_tokens_total": bad_tokens_total,
        "missing_cost_known": missing_cost_known,
        "bad_cost_known": bad_cost_known,
        "bad_complete_flag": bad_complete_flag,
        "bad_record_counts": bad_record_counts,
        "bad_requests_known": bad_requests_known,
        "bad_tool_name_sum": bad_tool_name_sum,
        "bad_group_partition": bad_group_partition,
        "bad_ticket_count": bad_ticket_count,
        "bad_degraded": bad_degraded,
        "bad_retention_days": bad_retention_days,
    }
    payload = tmp_path / "cases.json"
    payload.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    script = tmp_path / "guard_probe.mjs"
    script.write_text(
        "\n".join(
            [
                "import { readFileSync } from 'node:fs';",
                "import { pathToFileURL } from 'node:url';",
                f"const mod = await import(pathToFileURL({json.dumps(str(USAGE_JS.resolve()))}).href);",
                "const cases = JSON.parse(readFileSync(process.argv[2], 'utf8'));",
                "const out = {};",
                "for (const [name, value] of Object.entries(cases)) {",
                "  out[name] = [mod.isUsageSummary(value), mod.usageLoadState(value)];",
                "}",
                "process.stdout.write(JSON.stringify(out));",
            ]
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [node, str(script), str(payload)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    results = json.loads(proc.stdout)
    assert results["valid"] == [True, "ready"]
    assert results["null"] == [False, "missing"]
    for name in (
        "empty",
        "todo_only",
        "string",
        "missing_totals",
        "wrong_tokens",
        "missing_retention",
        "bad_by_ticket",
        "bad_cost_type",
        "future_version",
        "missing_version",
        "bad_tokens_total",
        "missing_cost_known",
        "bad_cost_known",
        "bad_complete_flag",
        "bad_record_counts",
        "bad_requests_known",
        "bad_tool_name_sum",
        "bad_group_partition",
        "bad_ticket_count",
        "bad_degraded",
        "bad_retention_days",
    ):
        assert results[name] == [False, "error"], f"{name}: {results[name]}"
