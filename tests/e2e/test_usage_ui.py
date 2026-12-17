"""157e: the UI usage/cost panel source and built bundle (read-only)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

UI_DIR = Path(__file__).resolve().parents[2] / "src" / "ui"
MAIN_TSX = UI_DIR / "src" / "main.tsx"
SERVER_TS = UI_DIR / "server" / "index.ts"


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
