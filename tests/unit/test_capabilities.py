"""Unit: #24 capability vocabulary -> Claude argv and executor wiring.

Only package-root public entries are imported (CLAUDE.md #3/#4). The end-to-end
"flags really reach the child process" check lives in ``ticket_24.py``; this
test pins the mapping and the constructor contract.
"""

from __future__ import annotations

import pytest

from se.roles import load_roles
from se.runtime import CliAgentExecutor, capabilities_to_claude_args

pytestmark = pytest.mark.unit

READ_TOOLS = {"Read", "Glob", "Grep"}
WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
SHELL_TOOLS = {"Bash"}


def _allowed_tools(argv: list[str]) -> set[str]:
    assert "--allowedTools" in argv, argv
    return set(argv[argv.index("--allowedTools") + 1].split(","))


def test_fs_read_maps_to_read_only_tools() -> None:
    tools = _allowed_tools(capabilities_to_claude_args({"fs:read"}))
    assert tools & READ_TOOLS
    assert not tools & WRITE_TOOLS
    assert not tools & SHELL_TOOLS


def test_full_capabilities_map_to_read_write_and_shell() -> None:
    tools = _allowed_tools(capabilities_to_claude_args({"fs:read", "fs:write", "shell"}))
    assert tools & READ_TOOLS
    assert tools & WRITE_TOOLS
    assert tools & SHELL_TOOLS


def test_no_capabilities_maps_to_no_argv() -> None:
    assert capabilities_to_claude_args(set()) == []


@pytest.mark.parametrize("capability", ["network", "mcp:filesystem", "fs:exec"])
def test_v1_rejects_ungranted_and_unknown_capabilities(capability: str) -> None:
    with pytest.raises(ValueError):
        capabilities_to_claude_args({capability})


def test_coder_can_write_but_reviewer_cannot() -> None:
    """Acceptance (b): the role vocabulary drives the mapped allow-list."""
    roles = load_roles()
    coder_tools = _allowed_tools(capabilities_to_claude_args(roles["coder"].capabilities))
    reviewer_argv = capabilities_to_claude_args(roles["reviewer"].capabilities)
    assert coder_tools & WRITE_TOOLS
    assert reviewer_argv == []


def test_executor_carries_mapped_flags_in_its_command() -> None:
    executor = CliAgentExecutor(
        command="claude",
        capabilities=("fs:read", "fs:write", "shell"),
        timeout_s=10.0,
    )
    tools = _allowed_tools(list(executor.command))
    assert tools & READ_TOOLS
    assert tools & WRITE_TOOLS
    assert tools & SHELL_TOOLS
    command = list(executor.command)
    assert command[command.index("--permission-mode") + 1] == "acceptEdits"


def test_executor_rejects_capabilities_for_explicit_argv() -> None:
    with pytest.raises(ValueError):
        CliAgentExecutor(command=("python", "fake.py"), capabilities=("fs:read",))
