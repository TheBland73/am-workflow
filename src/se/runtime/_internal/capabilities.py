"""Map the neutral capability vocabulary to Claude Code argv (#24 / D-025 / D-041).

``role.yaml`` declares ``fs:read`` / ``fs:write`` / ``shell``; a harness adapter
turns them into native parameters. For the v1 ``claude`` harness that parameter
is ``--allowedTools`` (verified with ``claude --help``: "Comma or space-separated
list of tool names to allow").

v1 grants neither ``network`` nor any ``mcp:<name>`` (D-041), and an unknown
word is a startup error rather than a silently dropped permission (D-025).
"""

from __future__ import annotations

from collections.abc import Iterable

#: Tool names understood by Claude Code. Only the intersection with the ticket's
#: capabilities is passed, so e.g. an ``fs:read`` role can never write a file.
_READ_TOOLS: tuple[str, ...] = ("Read", "Glob", "Grep")
_WRITE_TOOLS: tuple[str, ...] = ("Write", "Edit", "NotebookEdit")
_SHELL_TOOLS: tuple[str, ...] = ("Bash",)

_V1_CAPABILITIES = frozenset({"fs:read", "fs:write", "shell"})
_MCP_PREFIX = "mcp:"


def capabilities_to_claude_args(capabilities: Iterable[str]) -> list[str]:
    """Return ``claude`` argv for *capabilities*, or ``[]`` when none are granted.

    Raises ``ValueError`` for ``network``, any ``mcp:<name>``, and unknown words:
    v1 must fail at startup instead of running with an over-broad allow-list.
    """
    if isinstance(capabilities, str):
        raise ValueError("capabilities 必须是能力词条集合，而不是单个字符串")
    words = list(capabilities)
    if not all(isinstance(word, str) for word in words):
        raise ValueError(f"capabilities 只能包含字符串，当前为 {words!r}")
    granted = set(words)
    if "network" in granted:
        raise ValueError("v1 不授予 network 能力（D-041）")
    if any(word.startswith(_MCP_PREFIX) for word in words):
        raise ValueError("v1 不接 MCP（D-041）")
    unknown = sorted(granted - _V1_CAPABILITIES)
    if unknown:
        raise ValueError(f"未知能力：{', '.join(unknown)}（v1 只接受 fs:read / fs:write / shell）")

    tools: list[str] = []
    if "fs:read" in granted:
        tools.extend(_READ_TOOLS)
    if "fs:write" in granted:
        tools.extend(_WRITE_TOOLS)
    if "shell" in granted:
        tools.extend(_SHELL_TOOLS)
    if not tools:
        return []
    return ["--allowedTools", ",".join(tools)]


__all__ = ["capabilities_to_claude_args"]
