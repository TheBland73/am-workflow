"""工具执行：不支持子进程的事件循环要能退回线程里跑命令。

uvicorn --reload 在 Windows 上跑的是 SelectorEventLoop，`asyncio.create_subprocess_shell`
会抛 `NotImplementedError`。VERIFY 节点和开发节点都要执行命令，这条回退不能丢。
"""
from __future__ import annotations

import asyncio

import pytest

from app.artifacts.store import workspace_dir
from app.toolkit.registry import Toolbox


def _box() -> Toolbox:
    box = Toolbox(workspace_dir("toolbox-shell"), allow_shell=True)
    box.workspace.mkdir(parents=True, exist_ok=True)
    return box


def test_shell_falls_back_when_loop_has_no_subprocess_support(monkeypatch):
    async def boom(*args, **kwargs):
        raise NotImplementedError()

    monkeypatch.setattr(asyncio, "create_subprocess_shell", boom)
    outcome = asyncio.run(_box().execute(
        "run_command", {"command": 'python -c "print(41 + 1)"', "timeout_s": 60}))
    assert outcome.is_error is False
    assert "[exit code: 0]" in outcome.output
    assert "42" in outcome.output


def test_shell_reports_failure_exit_code(monkeypatch):
    async def boom(*args, **kwargs):
        raise NotImplementedError()

    monkeypatch.setattr(asyncio, "create_subprocess_shell", boom)
    outcome = asyncio.run(_box().execute(
        "run_command", {"command": 'python -c "import sys; sys.exit(3)"', "timeout_s": 60}))
    assert outcome.is_error is True
    assert "[exit code: 3]" in outcome.output


def test_shell_without_permission_is_rejected():
    box = Toolbox(workspace_dir("toolbox-shell"), allow_shell=False)
    outcome = asyncio.run(box.execute("run_command", {"command": "echo hi"}))
    assert outcome.is_error is True
    assert "不允许执行命令" in outcome.output


@pytest.mark.parametrize("command", ["", "   "])
def test_empty_command_is_rejected(command):
    outcome = asyncio.run(_box().execute("run_command", {"command": command}))
    assert outcome.is_error is True
