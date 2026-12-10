"""进程树回收（S15 · 03 R3）：超时后孙进程不能变孤儿。

验收口径见 `docs/refactor/plans/03-Agent运行环境.md` §5 A3：超时后残留进程数 = 0。
不引入 psutil：用 PowerShell `Win32_Process`（Windows）/ `pgrep`（POSIX）按命令行里的
唯一标记查进程，两端都能在没有第三方依赖的 CI 上跑。
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from app.toolkit import procs
from app.toolkit.registry import Toolbox


def _pids_with(marker: str) -> list[int]:
    """按命令行里的唯一标记找进程（标记只出现在孙进程的命令行里）。"""
    if os.name == "nt":
        # 只看 python 进程：查询自身的 PowerShell 命令行里也带着 marker，不能算命中。
        script = ("(Get-CimInstance Win32_Process | Where-Object { $_.Name -like '*python*' "
                  f"-and $_.CommandLine -like '*{marker}*' }}).ProcessId")
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=30, check=False)
        return [int(item) for item in (out.stdout or "").split() if item.strip().isdigit()]
    out = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True,
                         timeout=30, check=False)
    return [int(item) for item in (out.stdout or "").split() if item.strip().isdigit()]


def _wait_until(predicate, timeout_s: float = 15.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return False


async def _wait_pids(marker: str, present: bool, timeout_s: float = 15.0) -> bool:
    """异步轮询：不能阻塞事件循环，否则被测任务根本没机会启动。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if bool(await asyncio.to_thread(_pids_with, marker)) is present:
            return True
        await asyncio.sleep(0.2)
    return False


def _make_tree(tmp_path: Path) -> tuple[str, Path]:
    marker = f"amtree{uuid.uuid4().hex[:10]}"
    grandchild = tmp_path / f"{marker}.py"
    grandchild.write_text("import time\nwhile True:\n    time.sleep(0.2)\n", encoding="utf-8")
    child = tmp_path / "child.py"
    child.write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, r'{grandchild}'])\n"
        "while True:\n    time.sleep(0.2)\n",
        encoding="utf-8",
    )
    return marker, child


def _cleanup(marker: str) -> None:
    for pid in _pids_with(marker):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            with contextlib.suppress(OSError):
                os.kill(pid, 9)


def test_kill_tree_removes_grandchild(tmp_path) -> None:
    marker, child = _make_tree(tmp_path)
    try:
        async def go():
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(child), cwd=str(tmp_path), **procs.spawn_kwargs())
            assert _wait_until(lambda: bool(_pids_with(marker))), "孙进程未启动"
            killed = await procs.kill_tree(proc, grace_ms=150)
            await proc.wait()
            return killed

        assert asyncio.run(go()) is True
        assert _wait_until(lambda: not _pids_with(marker)), "仍有残留进程"
    finally:
        _cleanup(marker)


def test_kill_tree_disabled_keeps_grandchild(tmp_path) -> None:
    marker, child = _make_tree(tmp_path)
    try:
        async def go():
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(child), cwd=str(tmp_path), **procs.spawn_kwargs())
            assert _wait_until(lambda: bool(_pids_with(marker))), "孙进程未启动"
            killed = await procs.kill_tree(proc, grace_ms=150, enabled=False)
            await proc.wait()
            return killed

        assert asyncio.run(go()) is False
        time.sleep(0.5)
        # 开关关掉时只杀直接子进程，孙进程会留下来——这正是需要整树回收的理由。
        assert _pids_with(marker), "关闭树杀后孙进程不应被回收"
    finally:
        _cleanup(marker)


def test_toolbox_timeout_kills_tree_and_reports_code(tmp_path) -> None:
    marker, child = _make_tree(tmp_path)
    try:
        box = Toolbox(tmp_path, allow_shell=True, v2=False, guard=False, kill_tree=True)
        command = f'"{sys.executable}" "{child}"'
        outcome = asyncio.run(box.execute("run_command", {"command": command, "timeout_s": 5}))
        assert outcome.is_error is True
        assert outcome.code == "E_TIMEOUT"
        assert "命令超时" in outcome.output
        assert _wait_until(lambda: not _pids_with(marker)), "超时后仍有残留进程"
    finally:
        _cleanup(marker)


def test_toolbox_cancellation_kills_tree(tmp_path) -> None:
    marker, child = _make_tree(tmp_path)
    try:
        box = Toolbox(tmp_path, allow_shell=True, v2=False, guard=False, kill_tree=True)
        command = f'"{sys.executable}" "{child}"'

        async def go():
            task = asyncio.create_task(
                box.execute("run_command", {"command": command, "timeout_s": 120}))
            assert await _wait_pids(marker, present=True), "孙进程未启动"
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await _wait_pids(marker, present=False), "节点级取消后仍有残留进程"

        asyncio.run(go())
    finally:
        _cleanup(marker)
