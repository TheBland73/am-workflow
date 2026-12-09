"""单实例锁（03 R11）：转调 tools/instance_lock.test.mjs。"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不在 PATH")
def test_instance_lock_node_suite() -> None:
    done = subprocess.run(
        ["node", "--test", str(ROOT / "tools" / "instance_lock.test.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, (done.stdout or "") + (done.stderr or "")
