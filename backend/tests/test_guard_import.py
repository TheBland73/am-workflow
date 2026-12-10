"""导入方向守卫反例：模块级逆导入必须红，函数体内延迟导入必须绿。"""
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
            str(TOOLS / "import_direction_guard.py"),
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


def test_module_level_back_import_fails(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/engine/x.py", "from app.api import runs\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "FAIL" in proc.stdout


def test_function_level_back_import_passes(tmp_path: Path) -> None:
    write(
        tmp_path,
        "backend/app/engine/x.py",
        "def load():\n    from app.api import runs\n    return runs\n",
    )
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 0, proc.stdout
