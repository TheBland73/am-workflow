"""外部 harness 适配器的公共零件。

这里只放三件「与具体 CLI 无关」的东西：目录快照、NDJSON 归一化、进程组收尸。
谁家的 CLI 都长成子进程 + 一行一条事件，差异在 ``build_argv`` 与事件词表，
那些属于各自的 ``pi.py`` / ``claude.py``。

红线 5：本模块不得出现提示词模板、工具实现、模型 SDK。
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from am_contracts.harness import HarnessEvent

__all__ = [
    "LOG_DIR_ENV",
    "changed_between",
    "kill_tree",
    "new_log_path",
    "snapshot_tree",
    "translate_line",
]

#: 原始日志落盘目录，缺省放系统临时目录——不进 workspace，不碰产物唯一写入口。
LOG_DIR_ENV = "AM_HARNESS_LOG_DIR"

#: 目录快照要跳过的目录名（会话缓存、字节码、版本库）。
_SKIP_DIRS = frozenset(
    {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".pi"}
)

_EVENT_KINDS = frozenset(
    {"session", "turn", "message", "tool_call", "tool_result", "log", "error"}
)


def _iter_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        out.extend(Path(dirpath) / name for name in filenames)
    return out


def snapshot_tree(root: Path) -> dict[str, tuple[int, int]]:
    """给目录拍一张「相对路径 → (mtime_ns, size)」的快照。

    外部 agent 改了哪些文件由前后两张快照比对得出，不让它自己汇报——
    自报的改动清单没法验，而快照可以。
    """
    base = Path(root)
    if not base.is_dir():
        return {}
    snap: dict[str, tuple[int, int]] = {}
    for path in _iter_files(base):
        try:
            stat = path.stat()
        except OSError:
            continue
        try:
            key = path.relative_to(base).as_posix()
        except ValueError:  # pragma: no cover - os.walk 保证在 root 之下
            continue
        snap[key] = (stat.st_mtime_ns, stat.st_size)
    return snap


def changed_between(
    before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]
) -> tuple[str, ...]:
    """两张快照之间「新增或改过」的相对路径，按字典序返回。"""
    return tuple(
        sorted(name for name, sig in after.items() if before.get(name) != sig)
    )


def _writable(path: Path) -> bool:
    """能建目录、能写文件才算数。

    ``os.environ["TEMP"]`` 存在不等于可写（受限账户、沙箱、只读挂载都很常见），
    直接 ``mkdir`` 会在运行中途炸掉——这条探针就是为了让「日志写哪儿」在启动时定死。
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False
    return True


def _log_root() -> Path:
    """日志根目录：显式 env 优先，其次系统临时目录，最后用户主目录。

    探针全部失败时退回 ``Path.cwd()``：宁可写进当前目录，也不要因为写不了日志而丢掉整次运行
    （日志是排障用的，缺了它 ``raw_log_path`` 就成空指针）。
    """
    override = os.environ.get(LOG_DIR_ENV)
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    candidates.append(Path(tempfile.gettempdir()) / "am-harness")
    candidates.append(Path.home() / ".am-harness" / "logs")
    for candidate in candidates:
        if _writable(candidate):
            return candidate
    return Path.cwd()


def new_log_path(provider: str) -> Path:
    """给一次运行分配原始日志路径：``<root>/<provider>-<ts>-<pid>.ndjson``。"""
    root = _log_root()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return root / f"{provider}-{stamp}-{os.getpid()}.ndjson"


def translate_line(line: str) -> HarnessEvent:
    """把一行 NDJSON 归一化成 ``HarnessEvent``。

    认不出 ``type`` 的行不算错：外部 CLI 会插进度行、空行、纯文本；
    它们一律落到 ``kind="log"``，原始行放 ``raw``。**不丢数据，也不假装理解。**
    """
    text = line.rstrip("\r\n")
    if not text.strip():
        return HarnessEvent(kind="log", raw=text)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return HarnessEvent(kind="log", raw=text)
    if not isinstance(payload, dict):
        return HarnessEvent(kind="log", raw=text)
    kind = str(payload.get("type") or payload.get("kind") or "").strip()
    # 各家 CLI 的词表不一样，这里只认「族」：message_* / tool_* / turn / session / error。
    # 认不出的落 log——**不猜语义**，但要留下原文。
    if kind.startswith("message") or kind == "assistant":
        kind = "message"
    elif kind in {"tool_use", "tool_call", "tool_start"}:
        kind = "tool_call"
    elif kind in {"tool_result", "tool_end"}:
        kind = "tool_result"
    elif kind.startswith("agent") or kind.startswith("turn"):
        kind = "turn"
    elif kind not in _EVENT_KINDS:
        kind = "log"
    return HarnessEvent(kind=kind, payload=payload, raw=text)


def kill_tree(proc: Any) -> None:
    """杀掉子进程**整棵**：POSIX 杀进程组，Windows 交给 ``taskkill /T``。

    只 ``proc.kill()`` 会留下一串孙进程继续写文件，下一次快照就分不清是谁改的。

    Windows 上**不要**用 ``signal.CTRL_BREAK_EVENT``：只有当目标确实是独立进程组组长时它才
    只打到那边，否则会广播到控制台进程组——实测把跑测试的 pytest 一起打死（0xC000013A）。
    """
    if proc is None or proc.returncode is not None:
        return
    if sys.platform == "win32":  # pragma: no cover - Windows 专用分支
        done = subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
        )
        if done.returncode != 0:
            proc.kill()
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)  # pragma: no cover - POSIX 专用
    except (ProcessLookupError, PermissionError):
        proc.kill()
