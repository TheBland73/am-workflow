"""子进程生命周期：进程组创建、整树回收与输出限流（S15 · 03 R3）。

只做操作系统层的事，不依赖 registry：
- `spawn_kwargs()`：让每个子进程落在自己的进程组里（POSIX `start_new_session`，
  Windows `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`）；
- `kill_tree()`：超时/取消时把整棵树收掉，Windows 用 `taskkill /T /F`，
  POSIX 先 `terminate()` 宽限，再 `killpg(SIGKILL)` + `pkill -P` 兜底；
- `run_shell()` / `run_shell_sync()`：带 1MB 上限的读管道，超时返回 `timed_out`，
  调用方负责把结果翻成 ToolOutcome。

异步路径给 Proactor 事件循环；`--reload` 下的 SelectorEventLoop 不支持子进程，
registry 会退回 `run_shell_sync()`（线程里跑）。
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
# 优雅终止的宽限：POSIX 先 TERM；Windows 直接 taskkill /T /F，没有这一步。
KILL_GRACE_MS = 2500
READ_CHUNK = 65536
_READER_JOIN_S = 2.0


@dataclass
class RunResult:
    output: bytes
    exit_code: int
    timed_out: bool = False
    truncated: bool = False
    tree_killed: bool = False


def spawn_kwargs() -> dict:
    """`create_subprocess_*` / `Popen` 共用的进程组参数。"""
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": True}


def _drain(stream, limit: int | None, buf: list[bytes], state: dict) -> None:
    """把管道读进内存，超过 `limit` 的字节只计数不保留（继续读，避免管道回压）。"""
    while True:
        chunk = stream.read(READ_CHUNK)
        if not chunk:
            break
        state["total"] += len(chunk)
        if limit is None or state["kept"] < limit:
            take = chunk if limit is None else chunk[: limit - state["kept"]]
            buf.append(take)
            state["kept"] += len(take)
        if limit is not None and state["total"] > limit:
            state["truncated"] = True


async def _drain_async(stream, limit: int | None, buf: list[bytes], state: dict) -> None:
    while True:
        chunk = await stream.read(READ_CHUNK)
        if not chunk:
            break
        state["total"] += len(chunk)
        if limit is None or state["kept"] < limit:
            take = chunk if limit is None else chunk[: limit - state["kept"]]
            buf.append(take)
            state["kept"] += len(take)
        if limit is not None and state["total"] > limit:
            state["truncated"] = True


async def _wait_exit(proc, timeout_ms: int) -> bool:
    try:
        await asyncio.wait_for(proc.wait(), timeout_ms / 1000)
        return True
    except (TimeoutError, ProcessLookupError):
        return False


async def kill_tree(proc, *, grace_ms: int = KILL_GRACE_MS, enabled: bool = True) -> bool:
    """回收进程树；返回是否走了整树路径（`enabled=False` 时只杀直接子进程）。"""
    if proc.returncode is not None:
        return False
    if not enabled:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await _wait_exit(proc, grace_ms)
        return False
    if IS_WINDOWS:
        # cmd.exe 收到 TerminateProcess 会立刻死，孙进程留下来；直接 /T 才收得干净。
        await _taskkill(proc.pid)
    else:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        # 直接子进程可能在宽限期内先退出，但同组的孙进程会变成孤儿；
        # 所以宽限期结束后必须无条件回收整个进程组，不能以子进程退出为由跳过。
        await _wait_exit(proc, grace_ms)
        _killpg(proc.pid)
    await _wait_exit(proc, KILL_GRACE_MS)
    return True


async def _taskkill(pid: int) -> None:
    try:
        killer = await asyncio.create_subprocess_exec(
            "taskkill", "/PID", str(pid), "/T", "/F",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(killer.wait(), 10)
    except (FileNotFoundError, NotImplementedError, OSError, TimeoutError):
        pass


def _killpg(pid: int) -> None:
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return
    # pid 就是进程组号（spawn 用 start_new_session=True，pgid == 子进程 pid）。
    # 不能用 os.getpgid(pid)：直接子进程被回收后它会抛 ProcessLookupError，
    # 而孙进程仍留在该进程组里，需要按组号继续发信号。
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
    # `killpg` 在进程组已散时可能什么也杀不到；按父子关系再扫一遍直接子进程。
    with contextlib.suppress(OSError):
        subprocess.run(["pkill", "-P", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def kill_tree_sync(proc: subprocess.Popen, *, grace_ms: int = KILL_GRACE_MS,
                   enabled: bool = True) -> bool:
    """`run_shell_sync` 使用：线程里没有事件循环，回收整棵树的同步版本。"""
    if proc.poll() is not None:
        return False
    if not enabled:
        with contextlib.suppress(OSError):
            proc.kill()
        return False
    if not IS_WINDOWS:
        with contextlib.suppress(OSError):
            proc.terminate()
        # 同步路径同理：proc.wait() 成功只说明直接子进程死了，孙进程可能还活着，
        # 宽限期结束后必须无条件回收整个进程组。
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=grace_ms / 1000)
    _killpg(proc.pid)
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        proc.wait(timeout=KILL_GRACE_MS / 1000)
    return True


async def run_shell(command: str, *, cwd: Path, env: dict, timeout_s: float,
                    limit_bytes: int | None = None,
                    kill_tree_on_timeout: bool = True) -> RunResult:
    """异步执行一条 shell 命令；超时/取消都会回收整棵树。"""
    proc = await asyncio.create_subprocess_shell(
        command, cwd=str(cwd), stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, env=env, **spawn_kwargs(),
    )
    buf: list[bytes] = []
    state = {"total": 0, "kept": 0, "truncated": False}
    reader = asyncio.create_task(_drain_async(proc.stdout, limit_bytes, buf, state))
    timed_out = False
    tree_killed = False
    try:
        await asyncio.wait_for(proc.wait(), timeout_s)
    except TimeoutError:
        timed_out = True
        tree_killed = await kill_tree(proc, enabled=kill_tree_on_timeout)
    except asyncio.CancelledError:
        # 节点级超时 / stop：调度器取消的是这次执行，子进程树必须一起带走。
        with contextlib.suppress(BaseException):
            await asyncio.shield(kill_tree(proc, enabled=kill_tree_on_timeout))
        reader.cancel()
        raise
    try:
        await asyncio.wait_for(reader, _READER_JOIN_S)
    except TimeoutError:
        # 主进程已退出但孙进程还握着管道：不再等，保留已读到的部分。
        reader.cancel()
        with contextlib.suppress(BaseException):
            await reader
        state["truncated"] = True
    return RunResult(
        output=b"".join(buf),
        exit_code=proc.returncode if proc.returncode is not None else -1,
        timed_out=timed_out,
        truncated=bool(state["truncated"]),
        tree_killed=tree_killed,
    )


def run_shell_sync(command: str, *, cwd: Path, env: dict, timeout_s: float,
                   limit_bytes: int | None = None,
                   kill_tree_on_timeout: bool = True) -> RunResult:
    """同步回退：SelectorEventLoop 不支持子进程时由 `asyncio.to_thread` 调用。"""
    proc = subprocess.Popen(
        command, cwd=str(cwd), shell=True, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **spawn_kwargs(),
    )
    buf: list[bytes] = []
    state = {"total": 0, "kept": 0, "truncated": False}
    reader = threading.Thread(
        target=_drain, args=(proc.stdout, limit_bytes, buf, state), daemon=True)
    reader.start()
    timed_out = False
    tree_killed = False
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        tree_killed = kill_tree_sync(proc, enabled=kill_tree_on_timeout)
    reader.join(timeout=_READER_JOIN_S)
    if reader.is_alive():
        state["truncated"] = True
        with contextlib.suppress(OSError):
            proc.stdout.close()
    return RunResult(
        output=b"".join(buf),
        exit_code=proc.returncode if proc.returncode is not None else -1,
        timed_out=timed_out,
        truncated=bool(state["truncated"]),
        tree_killed=tree_killed,
    )
