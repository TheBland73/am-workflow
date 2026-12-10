"""分支守卫反例：名字不合规必须红，合规名必须绿。

口径见 docs/refs/naming.md 第 4 节；脚本只读，不碰仓库状态。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "branch_name_check.py"


def run_guard(branch: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(TOOL), branch],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.mark.parametrize(
    "branch",
    [
        "main",
        "refactor/s5-branch-terminology",
        "archive/01-core-robustness",
        "test/adapter-wiring",
    ],
)
def test_compliant_branch_passes(branch: str) -> None:
    proc = run_guard(branch)
    assert proc.returncode == 0, proc.stdout
    assert "通过" in proc.stdout


@pytest.mark.parametrize(
    "branch",
    [
        "batch/S3-rename-api-engine-top",  # 前缀不在白名单 + 大写
        "feat/docs/refactor/backlog/q-01-test-baseline-drift",  # 多级路径 + 超长
        "feat/Upper-Case",  # 非 kebab-case
    ],
)
def test_invalid_shape_fails(branch: str) -> None:
    proc = run_guard(branch)
    assert proc.returncode == 1
    assert "失败" in proc.stdout


def test_banned_segment_fails() -> None:
    proc = run_guard("safety/wip-20261205")
    assert proc.returncode == 1
    assert "wip" in proc.stdout


def test_overlong_branch_fails() -> None:
    proc = run_guard("feat/" + "-".join(["segment"] * 6))
    assert proc.returncode == 1
    assert "长度" in proc.stdout


def test_empty_branch_fails() -> None:
    proc = run_guard("")
    assert proc.returncode == 1
    assert "为空" in proc.stdout
