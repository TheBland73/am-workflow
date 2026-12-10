"""CSS 前缀守卫反例：白名单外前缀必须红，白名单内前缀必须绿。"""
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
            str(TOOLS / "css_prefix_guard.py"),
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


def test_unknown_prefix_fails(tmp_path: Path) -> None:
    write(tmp_path, "frontend/src/bad.css", ".zzz-x { color: red; }\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "NEW" in proc.stdout
    assert "zzz" in proc.stdout


def test_whitelisted_prefix_passes(tmp_path: Path) -> None:
    write(tmp_path, "frontend/src/ok.css", ".mc-x { color: red; }\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 0, proc.stdout
