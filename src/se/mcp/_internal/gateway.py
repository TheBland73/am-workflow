"""MCP gateway: per-run lifecycle, permission boundaries and audit events (D-108)."""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NoReturn

from .resources import ResourceAccess
from .config import (
    MCP_TOOL_PREFIX,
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
    _ADAPTERS,
    config_snapshot,
    resolve_tool_reference,
)


class McpGateway(ResourceAccess):
    """Owns MCP servers for one run and enforces role / ticket permissions.

    ``start_all`` starts each configured server once (shared across roles),
    validates the version lock and discovers tools. Tool calls are checked
    against the role's server grant, the role's optional ``tools`` allowlist and
    an optional ticket-level ``mcp_tools`` narrowing list. Every decision emits
    an audit event (see ADR-143 §6); secrets never appear in events or snapshots.
    """

    def __init__(
        self,
        roles: Mapping[str, Any],
        *,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._roles = dict(roles)
        self._event_sink = event_sink
        self._specs: dict[str, McpServerSpec] = {}
        self._role_servers: dict[str, tuple[str, ...]] = {}
        self._role_tool_limits: dict[tuple[str, str], frozenset[str]] = {}
        self._role_resource_limits: dict[tuple[str, str], frozenset[str]] = {}
        for code in sorted(self._roles):
            role = self._roles[code]
            specs = tuple(getattr(role, "mcp", ()) or ())
            names: list[str] = []
            for spec in specs:
                if not isinstance(spec, McpServerSpec):
                    raise McpConfigError(f"角色 {code} 的 MCP 配置不是 McpServerSpec")
                previous = self._specs.get(spec.name)
                if previous is not None and previous != spec:
                    raise McpConfigError(f"MCP server {spec.name!r} 在角色间配置冲突")
                self._specs[spec.name] = spec
                self._role_tool_limits[(code, spec.name)] = frozenset(spec.tools)
                self._role_resource_limits[(code, spec.name)] = frozenset(spec.resources)
                names.append(spec.name)
            grants = {
                word[4:]
                for word in getattr(role, "capabilities", ()) or ()
                if isinstance(word, str) and word.startswith(MCP_TOOL_PREFIX)
            }
            if grants != set(names):
                raise McpConfigError(
                    f"角色 {code} 的 MCP 能力授权与 mcp.servers 配置不一致（未授权或未知 server）"
                )
            self._role_servers[code] = tuple(names)
        self._connections: dict[str, McpConnection] = {}
        self._server_tools: dict[str, list[McpTool]] = {}
        self._server_resources: dict[str, list[McpResource]] = {}
        self._failed: dict[str, str] = {}
        self._events: list[dict[str, Any]] = []

    def snapshot(self) -> dict[str, Any]:
        return config_snapshot(self._roles)

    def _emit(self, event: dict[str, Any]) -> None:
        self._events.append(event)
        if self._event_sink is not None:
            self._event_sink(event)

    def drain_events(self) -> list[dict[str, Any]]:
        events, self._events = self._events, []
        return events

    def _redact(self, spec: McpServerSpec, text: str) -> str:
        for _key, var in spec.env:
            value = os.environ.get(var)
            if value:
                text = text.replace(value, "***")
        return text

    def start_all(self) -> dict[str, bool]:
        for name in sorted(self._specs):
            self._start_server(name)
        return {name: name not in self._failed for name in sorted(self._specs)}

    def _start_server(self, name: str) -> None:
        spec = self._specs[name]
        factory = _ADAPTERS.get(spec.transport)
        if factory is None:
            self._fail_server(name, spec, "start", McpConfigError("未注册传输适配器"))
            return
        connection: McpConnection | None = None
        try:
            connection = factory(spec)
            connection.start()
            tools = connection.list_tools()
            resources: list[McpResource] = []
            list_resources = getattr(connection, "list_resources", None)
            if callable(list_resources):
                try:
                    resources = list_resources()
                except McpProtocolError:
                    resources = []  # server without resources/list support
        except Exception as exc:
            if connection is not None:
                with contextlib.suppress(Exception):
                    connection.stop()
            phase = "version" if isinstance(exc, McpVersionError) else "start"
            self._fail_server(name, spec, phase, exc)
            return
        self._connections[name] = connection
        self._server_tools[name] = tools
        self._server_resources[name] = resources
        self._failed.pop(name, None)
        self._emit(
            {
                "event": "mcp_server_started",
                "server": name,
                "transport": spec.transport,
                "version": spec.version,
                "pid": connection.pid,
                "tool_count": len(tools),
                "resource_count": len(resources),
            }
        )
        self._emit(
            {
                "event": "mcp_tools_discovered",
                "server": name,
                "tools": [tool.id for tool in tools],
            }
        )
        self._emit(
            {
                "event": "mcp_resources_discovered",
                "server": name,
                "resources": [resource.id for resource in resources],
            }
        )

    def _fail_server(self, name: str, spec: McpServerSpec, phase: str, exc: BaseException) -> None:
        reason = self._redact(spec, str(exc))
        self._failed[name] = reason
        self._emit(
            {
                "event": "mcp_server_failed",
                "server": name,
                "transport": spec.transport,
                "phase": phase,
                "error_kind": type(exc).__name__,
                "reason": reason,
            }
        )

    def tools_for(self, role_code: str) -> list[McpTool]:
        if role_code not in self._role_servers:
            raise McpConfigError(f"未知角色：{role_code!r}")
        allowed: list[McpTool] = []
        for server in self._role_servers[role_code]:
            limit = self._role_tool_limits[(role_code, server)]
            for tool in self._server_tools.get(server, ()):
                if not limit or tool.name in limit:
                    allowed.append(tool)
        return allowed

    def _deny(self, role_code: str, tool: str, ticket_id: object, reason: str) -> NoReturn:
        self._emit(
            {
                "event": "mcp_call_denied",
                "role": role_code,
                "ticket_id": ticket_id,
                "tool": tool,
                "reason": reason,
            }
        )
        raise McpPermissionError(reason)

    def _ticket_allows(
        self,
        resolved: str,
        ids: list[str],
        ticket: Mapping[str, Any] | None,
    ) -> str | None:
        """Return a denial reason when a ticket narrows access away from *resolved*."""
        if not isinstance(ticket, Mapping) or "mcp_tools" not in ticket:
            return None
        raw = ticket.get("mcp_tools")
        if raw is None:
            return None
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            return "ticket.mcp_tools 必须是 MCP 工具限定名数组"
        allowed: set[str] = set()
        for item in raw:
            try:
                source, value = resolve_tool_reference(str(item), mcp_tools=ids)
            except McpError as exc:
                return str(exc)
            if source == "mcp":
                allowed.add(value)
        if resolved not in allowed:
            return f"ticket 权限边界拒绝调用 {resolved}"
        return None

    def call_tool(
        self,
        role_code: str,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        ticket: Mapping[str, Any] | None = None,
        ticket_id: object = None,
    ) -> McpToolResult:
        if ticket_id is None and isinstance(ticket, Mapping):
            ticket_id = ticket.get("id")
        args = dict(arguments or {})
        if role_code not in self._role_servers:
            self._deny(role_code, str(tool), ticket_id, f"未知角色或未授权 MCP：{role_code!r}")
        role_tools = self.tools_for(role_code)
        ids = [item.id for item in role_tools]
        requested = str(tool)
        if requested.startswith(MCP_TOOL_PREFIX) and "." in requested:
            server_name = requested[len(MCP_TOOL_PREFIX) :].split(".", 1)[0]
            if server_name in self._role_servers.get(role_code, ()) and server_name in self._failed:
                unavailable = self._failed[server_name]
                self._emit(
                    {
                        "event": "mcp_tool_failed",
                        "role": role_code,
                        "ticket_id": ticket_id,
                        "tool": requested,
                        "server": server_name,
                        "error_kind": "server_unavailable",
                        "reason": unavailable,
                    }
                )
                raise McpStartError(f"MCP server {server_name!r} 不可用：{unavailable}")
        try:
            source, resolved = resolve_tool_reference(requested, mcp_tools=ids)
        except McpError as exc:
            self._deny(role_code, str(tool), ticket_id, str(exc))
        assert source == "mcp"
        ticket_reason = self._ticket_allows(resolved, ids, ticket)
        if ticket_reason is not None:
            self._deny(role_code, resolved, ticket_id, ticket_reason)
        server, _, tool_name = resolved[len(MCP_TOOL_PREFIX) :].partition(".")
        connection = self._connections.get(server)
        if connection is None:
            self._emit(
                {
                    "event": "mcp_tool_failed",
                    "role": role_code,
                    "ticket_id": ticket_id,
                    "tool": resolved,
                    "server": server,
                    "error_kind": "server_unavailable",
                    "reason": self._failed.get(server, "MCP server 未启动"),
                }
            )
            raise McpStartError(
                f"MCP server {server!r} 不可用：{self._failed.get(server, '未启动')}"
            )
        spec = self._specs[server]
        started = time.monotonic()
        try:
            raw = connection.call_tool(tool_name, args)
            if isinstance(raw, Mapping) and raw.get("isError"):
                raise McpToolError(f"MCP 工具 {resolved} 返回错误")
            content = raw.get("content", []) if isinstance(raw, Mapping) else []
            items = (
                tuple(item for item in content if isinstance(item, Mapping))
                if isinstance(content, Sequence) and not isinstance(content, (str, bytes))
                else ()
            )
            result = McpToolResult(server=server, tool=tool_name, content=items)
        except McpError as exc:
            self._call_failed(role_code, resolved, server, ticket_id, spec, args, exc, started)
            raise
        except Exception as exc:
            wrapped = McpToolError(f"MCP 工具 {resolved} 调用失败：{exc}")
            self._call_failed(role_code, resolved, server, ticket_id, spec, args, wrapped, started)
            raise wrapped from exc
        self._emit(
            {
                "event": "mcp_tool_called",
                "role": role_code,
                "ticket_id": ticket_id,
                "tool": resolved,
                "server": server,
                "ok": True,
                "argument_keys": sorted(args),
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        )
        return result

    def _call_failed(
        self,
        role_code: str,
        resolved: str,
        server: str,
        ticket_id: object,
        spec: McpServerSpec,
        args: Mapping[str, Any],
        exc: McpError,
        started: float,
    ) -> None:
        reason = self._redact(spec, str(exc))
        kind = type(exc).__name__
        if isinstance(exc, (McpTimeoutError, McpCrashError)):
            self._failed[server] = reason
            connection = self._connections.pop(server, None)
            if connection is not None:
                with contextlib.suppress(Exception):
                    connection.stop()
            if isinstance(exc, McpTimeoutError):
                self._emit(
                    {
                        "event": "mcp_server_timeout",
                        "server": server,
                        "tool": resolved,
                        "timeout_s": spec.timeout_s,
                    }
                )
            else:
                self._emit(
                    {
                        "event": "mcp_server_crashed",
                        "server": server,
                        "tool": resolved,
                        "pid": getattr(connection, "pid", None),
                        "reason": reason,
                    }
                )
        self._emit(
            {
                "event": "mcp_tool_called",
                "role": role_code,
                "ticket_id": ticket_id,
                "tool": resolved,
                "server": server,
                "ok": False,
                "error_kind": kind,
                "argument_keys": sorted(args),
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        )
        self._emit(
            {
                "event": "mcp_tool_failed",
                "role": role_code,
                "ticket_id": ticket_id,
                "tool": resolved,
                "server": server,
                "error_kind": kind,
                "reason": reason,
            }
        )

    def health_check(self) -> dict[str, bool]:
        status: dict[str, bool] = {}
        for name in sorted(self._specs):
            connection = self._connections.get(name)
            if connection is None:
                status[name] = False
                continue
            try:
                connection.ping()
            except McpError as exc:
                spec = self._specs[name]
                self._failed[name] = self._redact(spec, str(exc))
                with contextlib.suppress(Exception):
                    connection.stop()
                self._connections.pop(name, None)
                self._emit(
                    {
                        "event": "mcp_server_crashed"
                        if isinstance(exc, McpCrashError)
                        else "mcp_server_failed",
                        "server": name,
                        "phase": "health",
                        "error_kind": type(exc).__name__,
                        "reason": self._failed[name],
                    }
                )
                status[name] = False
            else:
                status[name] = True
        return status

    def restart_server(self, name: str) -> bool:
        if name not in self._specs:
            raise McpConfigError(f"未知 MCP server：{name!r}")
        connection = self._connections.pop(name, None)
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.stop()
        self._failed.pop(name, None)
        self._start_server(name)
        return name in self._connections

    def stop_all(self) -> None:
        for name in sorted(self._specs):
            connection = self._connections.pop(name, None)
            if connection is not None:
                if getattr(connection, "alive", True) is False:
                    self._emit(
                        {
                            "event": "mcp_server_crashed",
                            "server": name,
                            "pid": getattr(connection, "pid", None),
                            "reason": "MCP server 在 run 期间自行退出",
                        }
                    )
                with contextlib.suppress(Exception):
                    connection.stop()
                self._emit({"event": "mcp_server_stopped", "server": name})

    def __enter__(self) -> McpGateway:
        self.start_all()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop_all()
