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
MAIN_TSX = UI_DIR / "src" / "main.tsx"
SERVER_TS = UI_DIR / "server" / "index.ts"
USAGE_JS = UI_DIR / "src" / "usage.js"


def _built_assets() -> list[Path]:
    assets = sorted((UI_DIR / "dist" / "assets").glob("index-*.js"))
    if not assets:
        pytest.fail("missing src/ui/dist; run `npm --prefix src/ui run build` first")
    return assets


def test_ui_source_contains_the_usage_cost_panel_contract() -> None:
    source = MAIN_TSX.read_text(encoding="utf-8")
    for needle in (
        "/data/usage.json",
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
        assert needle in source, f"main.tsx 缺少 UI 用量面板关键字段：{needle}"


def test_ui_server_allows_usage_sidecars() -> None:
    server = SERVER_TS.read_text(encoding="utf-8")
    start = server.index("const DATA_FILES")
    block = server[start : start + 500]
    assert '"usage.json"' in block
    assert '"usage.jsonl"' in block


def test_built_bundle_contains_the_usage_panel() -> None:
    assets = _built_assets()
    bundle = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in assets)
    assert "/data/usage.json" in bundle
    assert "用量与成本" in bundle
    assert "无 usage 记录" in bundle
    assert "cache_read" in bundle
    assert "cost_complete" in bundle


def test_ui_guards_usage_shape_and_has_an_error_boundary() -> None:
    """QA B2: a valid-JSON-but-malformed usage.json must degrade, not throw."""
    source = MAIN_TSX.read_text(encoding="utf-8")
    assert USAGE_JS.is_file()
    for needle in ("isUsageSummary", "usageLoadState", "UsageBoundary", "已降级显示"):
        assert needle in source, f"main.tsx 缺少 usage 形状守卫/ErrorBoundary 标记：{needle}"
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
    ):
        assert results[name] == [False, "error"], f"{name}: {results[name]}"
