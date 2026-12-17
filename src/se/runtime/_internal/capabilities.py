"""Map the neutral capability vocabulary to harness-native argv (D-025 / D-041 / #153).

``role.yaml`` declares ``fs:read`` / ``fs:write`` / ``shell``; each harness adapter
turns them into native parameters:

* ``claude`` -> ``--allowedTools`` (verified with ``claude --help``, #24);
* ``pi``     -> ``--tools`` allow-list (verified with ``pi --help`` 1.8.0, #153);
* ``dsh``    -> ``--permission-mode`` preset (verified with ``dsh headless --help``
  0.3.0-rc.3, #153). DSH headless has no per-tool allow-list flag, so the
  neutral capabilities are negotiated as its closest authority preset.

v1 grants neither ``network`` nor any ``mcp:<name>`` (D-041), and an unknown
word is a startup error rather than a silently dropped permission (D-025).
``capabilities_to_claude_args`` is the v1 public entry kept for compatibility;
``capabilities_to_harness_args`` dispatches by registered harness name.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

#: Tool names understood by Claude Code. Only the intersection with the ticket's
#: capabilities is passed, so e.g. an ``fs:read`` role can never write a file.
_READ_TOOLS: tuple[str, ...] = ("Read", "Glob", "Grep")
_WRITE_TOOLS: tuple[str, ...] = ("Write", "Edit", "NotebookEdit")
_SHELL_TOOLS: tuple[str, ...] = ("Bash",)

#: Built-in pi tool names (``pi --help`` 1.8.0); only the granted intersection
#: reaches ``--tools`` so the allow-list never widens beyond the role.
_PI_READ_TOOLS: tuple[str, ...] = ("read",)
_PI_WRITE_TOOLS: tuple[str, ...] = ("write", "edit")
_PI_SHELL_TOOLS: tuple[str, ...] = ("bash",)

#: DSH headless permission presets (``dsh headless --help`` 0.3.0-rc.3).
_DSH_WRITE_PRESET = "workspace-write"
_DSH_READ_PRESET = "read-only"

_V1_CAPABILITIES = frozenset({"fs:read", "fs:write", "shell"})
_MCP_PREFIX = "mcp:"


def _granted(capabilities: Iterable[str]) -> set[str]:
    """Validate the closed v1 vocabulary and return the granted set.

    Raises ``ValueError`` for a bare string, non-string entries, ``network``,
    any ``mcp:<name>``, and unknown words: v1 must fail at startup instead of
    running with an over-broad allow-list.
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
    return granted


def capabilities_to_claude_args(capabilities: Iterable[str]) -> list[str]:
    """Return ``claude`` argv for *capabilities*, or ``[]`` when none are granted."""
    granted = _granted(capabilities)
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


def capabilities_to_pi_args(capabilities: Iterable[str]) -> list[str]:
    """Return ``pi`` argv for *capabilities* (allow-list, never additive defaults).

    pi's ``--tools`` is an allow-list. An empty capability set therefore maps
    to ``--no-tools`` instead of ``[]``: omitting the flag would leave pi's
    default tool set enabled and silently over-grant the role.
    """
    granted = _granted(capabilities)
    tools: list[str] = []
    if "fs:read" in granted:
        tools.extend(_PI_READ_TOOLS)
    if "fs:write" in granted:
        tools.extend(_PI_WRITE_TOOLS)
    if "shell" in granted:
        tools.extend(_PI_SHELL_TOOLS)
    if not tools:
        return ["--no-tools"]
    return ["--tools", ",".join(tools)]


def capabilities_to_dsh_args(capabilities: Iterable[str]) -> list[str]:
    """Return ``dsh`` argv for *capabilities* (permission-preset negotiation).

    DSH headless exposes permission presets rather than a per-tool allow-list.
    Any capability that can mutate state (``fs:write`` or ``shell``) selects the
    write preset; read-only and empty sets stay on the least-privilege preset.
    """
    granted = _granted(capabilities)
    preset = _DSH_WRITE_PRESET if granted & {"fs:write", "shell"} else _DSH_READ_PRESET
    return ["--permission-mode", preset]


_MAPPERS: dict[str, Callable[[Iterable[str]], list[str]]] = {
    "claude": capabilities_to_claude_args,
    "pi": capabilities_to_pi_args,
    "dsh": capabilities_to_dsh_args,
}


def capabilities_to_harness_args(harness: str, capabilities: Iterable[str]) -> list[str]:
    """Dispatch the capability mapping to the named registered harness."""
    mapper = _MAPPERS.get(harness)
    if mapper is None:
        raise ValueError(f"未注册 harness：{harness!r}（已注册：{'、'.join(sorted(_MAPPERS))}）")
    return mapper(capabilities)


__all__ = [
    "capabilities_to_claude_args",
    "capabilities_to_dsh_args",
    "capabilities_to_harness_args",
    "capabilities_to_pi_args",
]
