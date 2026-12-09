"""CI 接线守卫：S20 收进来的校验器必须仍在 workflow 里跑。

口径见 `docs/guides/02-测试与质量门.md` 的七 job 表。只读 workflow 文本，
不解析 YAML（避免为一条配置断言引入依赖）；缺任何一条即失败。
"""
from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

REQUIRED_COMMANDS = (
    "tools/structure_audit.py --strict",
    "tools/docs_check.py --strict --all --anchor --cross naming",
    "tools/import_direction_guard.py --strict",
    "tools/openapi_snapshot.py --check",
    "tools/test_count_guard.py",
    "tools/css_prefix_guard.py --strict",
    "tools/convention_check.py --strict",
    "tools/evidence_check.py --changed",
    "tools/acceptance_check.py --check",
    "tools/events_snapshot.py --check",
    "tools/graph_spec_snapshot.py --check",
    "tools/change_lock.py --verify docs/changes/CHG-0001-spec-snapshots",
    "tools/bench_check.py --check",
    "tools/branch_name_check.py",
)


def test_ci_wires_every_gate() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    missing = [command for command in REQUIRED_COMMANDS if command not in text]
    assert not missing, f"CI 缺少门禁：{missing}"
