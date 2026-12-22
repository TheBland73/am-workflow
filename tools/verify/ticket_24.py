#!/usr/bin/env python
"""Acceptance script for #24 capability-mapping (D-098: non-implementer write).

Run from the repository root::

    uv run python tools/verify/ticket_24.py

On unmodified ``main`` this must fail with an ``AssertionError`` (the mapping
and the ``capabilities=`` constructor argument do not exist yet), never leak an
``ImportError``/``TypeError`` traceback.

Checks:

1. ``{"fs:read"}`` maps to a real Claude argv containing read tools and no
   write/shell tools.
2. ``{"fs:read", "fs:write", "shell"}`` contains write tools and ``Bash``.
3. ``network`` is rejected in v1.
4. ``mcp:<name>`` is rejected in v1.
5. An unknown capability such as ``fs:exec`` is rejected.
6. ``CliAgentExecutor(..., capabilities=...)`` passes the mapped flags to the
   child: a scripted fake ``claude`` records its argv and exits 0.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

#: Real Claude Code flags that can carry a tool allow-list (``claude --help``).
#: ``--allowedTools`` / ``--allowed-tools`` and ``--tools`` are the ones an
#: adapter may reasonably use; anything else is not a "claude 真实参数".
REAL_TOOL_FLAGS = ("--allowedTools", "--allowed-tools", "--tools")

READ_TOOLS = frozenset({"Read", "Glob", "Grep"})
WRITE_TOOLS = frozenset({"Write", "Edit", "NotebookEdit", "MultiEdit"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})

#: Any capitalised tool identifier in a flag value, including ``Bash(git *)``.
_TOOL_NAME = re.compile(r"\b([A-Z][A-Za-z0-9_]*)\b")


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _argv_list(args: Any) -> list[str]:
    if isinstance(args, (str, bytes)):
        return [args.decode() if isinstance(args, bytes) else args]
    return [str(part) for part in args]


def _tool_names(argv: Iterable[str]) -> tuple[set[str], bool]:
    """Return ``(tool names, used_a_real_claude_flag)`` from an argv sequence."""
    tokens = [str(token) for token in argv]
    names: set[str] = set()
    used_flag = False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        matched = False
        for flag in REAL_TOOL_FLAGS:
            if token == flag:
                matched = True
                used_flag = True
                i += 1
                while i < len(tokens) and not tokens[i].startswith("-"):
                    names.update(_TOOL_NAME.findall(tokens[i]))
                    i += 1
                break
            if token.startswith(flag + "="):
                matched = True
                used_flag = True
                names.update(_TOOL_NAME.findall(token.split("=", 1)[1]))
                i += 1
                break
        if not matched:
            i += 1
    return names, used_flag


def _mapping(capabilities_to_claude_args: Any, capabilities: Iterable[str]) -> list[str]:
    try:
        return _argv_list(capabilities_to_claude_args(set(capabilities)))
    except Exception as exc:  # noqa: BLE001 - reported with the capability set
        raise AssertionError(
            f"capabilities_to_claude_args({sorted(capabilities)!r}) 意外抛错："
            f"{type(exc).__name__}: {exc}"
        ) from exc


def _expect_rejected(capabilities_to_claude_args: Any, label: str, capability: str) -> None:
    try:
        capabilities_to_claude_args({capability})
    except Exception as exc:  # noqa: BLE001 - any startup rejection counts
        print(f"OK negative {label}: {type(exc).__name__}: {exc}")
        return
    raise AssertionError(f"capability {capability!r} 必须抛错（{label}），实际被接受")


def _write_fake_claude(tmp: Path) -> tuple[Path, Path]:
    """Create a scripted harness that records its argv and exits 0."""
    argv_file = tmp / "argv.json"
    recorder = tmp / "record_argv.py"
    recorder.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path({str(argv_file)!r}).write_text("
        "json.dumps(sys.argv[1:], ensure_ascii=False), encoding='utf-8')\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        fake = tmp / "claude.cmd"
        fake.write_text(
            f'@echo off\r\n"{sys.executable}" "{recorder}" %*\r\n',
            encoding="utf-8",
        )
    else:
        fake = tmp / "claude"
        fake.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{recorder}" "$@"\n',
            encoding="utf-8",
        )
        fake.chmod(0o755)
    return fake, argv_file


def main() -> int:
    try:
        from se.runtime import CliAgentExecutor, capabilities_to_claude_args
    except ImportError as exc:
        raise AssertionError(
            "#24 未实现：se.runtime.capabilities_to_claude_args / "
            f"CliAgentExecutor(capabilities=...) 不可用：{exc}"
        ) from None

    # 1-2: the mapping itself.
    read_only = _mapping(capabilities_to_claude_args, {"fs:read"})
    read_tools, read_flag = _tool_names(read_only)
    _assert(read_flag, f"fs:read 未使用真实 claude 工具参数：{read_only}")
    _assert(read_tools & READ_TOOLS, f"fs:read 缺少读工具：{sorted(read_tools)}")
    _assert(
        not (read_tools & WRITE_TOOLS),
        f"fs:read 不应含写工具：{sorted(read_tools & WRITE_TOOLS)}",
    )
    _assert(
        not (read_tools & SHELL_TOOLS),
        f"fs:read 不应含 shell 工具：{sorted(read_tools & SHELL_TOOLS)}",
    )
    print(f"OK fs:read -> {read_only}")

    full = _mapping(capabilities_to_claude_args, {"fs:read", "fs:write", "shell"})
    full_tools, full_flag = _tool_names(full)
    _assert(full_flag, f"fs:read+fs:write+shell 未使用真实 claude 工具参数：{full}")
    _assert(full_tools & READ_TOOLS, f"全能力缺少读工具：{sorted(full_tools)}")
    _assert(full_tools & WRITE_TOOLS, f"全能力缺少写工具：{sorted(full_tools)}")
    _assert(full_tools & SHELL_TOOLS, f"全能力缺少 shell 工具：{sorted(full_tools)}")
    print(f"OK fs:read+fs:write+shell -> {full}")

    # 3-5: v1 rejects network / MCP / unknown words.
    _expect_rejected(capabilities_to_claude_args, "network not granted in v1", "network")
    _expect_rejected(capabilities_to_claude_args, "mcp not used in v1", "mcp:foo")
    _expect_rejected(capabilities_to_claude_args, "unknown capability", "fs:exec")

    # 6: the executor must pass the mapped flags to the child process.
    capabilities = ("fs:read", "fs:write", "shell")
    with tempfile.TemporaryDirectory(prefix="se-cap-exec-") as raw_tmp:
        tmp = Path(raw_tmp)
        fake, argv_file = _write_fake_claude(tmp)
        try:
            executor = CliAgentExecutor(
                command=str(fake),
                capabilities=capabilities,
                timeout_s=10.0,
            )
        except TypeError as exc:
            raise AssertionError(
                f"#24 未实现：CliAgentExecutor 必须接受 capabilities= 关键字参数：{exc}"
            ) from None
        outcome = executor.run({"id": "capability-check"}, tmp / "run")
        _assert(
            outcome.get("returncode") == 0,
            f"假 claude 未正常退出：returncode={outcome.get('returncode')!r}",
        )
        recorded = json.loads(argv_file.read_text(encoding="utf-8"))
        child_tools, child_flag = _tool_names(recorded)
        _assert(child_flag, f"子进程 argv 未收到真实 claude 工具参数：{recorded}")
        _assert(child_tools & READ_TOOLS, f"子进程 argv 缺少读工具：{recorded}")
        _assert(child_tools & WRITE_TOOLS, f"子进程 argv 缺少写工具：{recorded}")
        _assert(child_tools & SHELL_TOOLS, f"子进程 argv 缺少 shell 工具：{recorded}")
        print(f"OK CliAgentExecutor argv -> {recorded}")

    print("OK #24 capabilities=fs:read,fs:write,shell network=rejected mcp=rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
