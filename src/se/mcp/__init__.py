"""MCP 接入领域包（Issue #143, D-108, ADR-143）。

角色通过 ``role.yaml`` 的 ``mcp:`` 声明本地 MCP server（stdio 传输），并通过
``capabilities: ["mcp:<name>"]`` 显式授权；本包负责配置解析、适配器注册、版本锁定、
本地 server 生命周期、工具治理与审计事件。公开 API 只在包根暴露（G-72）。
"""

from __future__ import annotations

from ._internal.config import (
    MCP_TOOL_PREFIX,
    PROTOCOL_VERSION,
    McpConfigError,
    McpConnection,
    McpCrashError,
    McpError,
    McpPermissionError,
    McpProtocolError,
    McpResource,
    McpServerSpec,
    McpStartError,
    McpTimeoutError,
    McpTool,
    McpToolError,
    McpToolResult,
    McpVersionError,
    config_snapshot,
    parse_mcp_server,
    register_mcp_adapter,
    registered_mcp_adapters,
    resolve_tool_reference,
    validate_skill_name,
)
from ._internal.gateway import McpGateway
from ._internal import stdio as _stdio  # noqa: F401  (registers the stdio adapter)

__all__ = [
    "MCP_TOOL_PREFIX",
    "PROTOCOL_VERSION",
    "McpConfigError",
    "McpConnection",
    "McpCrashError",
    "McpError",
    "McpGateway",
    "McpPermissionError",
    "McpProtocolError",
    "McpResource",
    "McpServerSpec",
    "McpStartError",
    "McpTimeoutError",
    "McpTool",
    "McpToolError",
    "McpToolResult",
    "McpVersionError",
    "config_snapshot",
    "parse_mcp_server",
    "register_mcp_adapter",
    "registered_mcp_adapters",
    "resolve_tool_reference",
    "validate_skill_name",
]
