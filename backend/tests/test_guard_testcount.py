"""用例计数守卫反例：低于基线必须红，达到基线必须绿。

子进程里跑 `pytest --collect-only`，样本只有一条用例，几秒内结束。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run_guard(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(TOOLS / "test_count_guard.py"),
            "--root",
            str(root),
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def make_fake_repo(root: Path, baseline: int) -> None:
    write(root, "backend/tests/test_fake.py", "def test_one():\n    assert True\n")
    write(root, "specs/test-baseline.txt", f"{baseline}\n")


def test_below_baseline_fails(tmp_path: Path) -> None:
    make_fake_repo(tmp_path, baseline=5)
    proc = run_guard(tmp_path)
    assert proc.returncode == 1
    assert "比基线少了" in proc.stderr


def test_baseline_met_passes(tmp_path: Path) -> None:
    make_fake_repo(tmp_path, baseline=1)
    proc = run_guard(tmp_path)
    assert proc.returncode == 0, proc.stderr
