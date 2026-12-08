"""文档守卫反例：坏引用与缺状态行必须红，修好后必须绿。"""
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
            str(TOOLS / "docs_check.py"),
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


def test_bad_reference_and_missing_header_fail(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/main.py", "x = 1\ny = 2\n")
    write(tmp_path, "docs/x.md", "# X\n\n看 `backend/app/main.py:99999`。\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "行号越界" in proc.stdout
    assert "缺少状态行" in proc.stdout


def test_fixed_reference_passes(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/main.py", "x = 1\n")
    write(
        tmp_path,
        "docs/x.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# X\n\n看 `backend/app/main.py:1`。\n",
    )
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 0, proc.stdout
