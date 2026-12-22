"""MCP resource discovery and read governance (D-108)."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Mapping, Sequence
from typing import Any, NoReturn

from .config import (
    McpConfigError,
    McpConnection,
    McpCrashError,
    McpError,
    McpPermissionError,
    McpResource,
    McpServerSpec,
    McpStartError,
    McpTimeoutError,
)


class ResourceAccess:
    """Mixin providing resource discovery / read with permission boundaries."""

    _role_servers: dict[str, tuple[str, ...]]
    _role_resource_limits: dict[tuple[str, str], frozenset[str]]
    _server_resources: dict[str, list[McpResource]]
    _connections: dict[str, McpConnection]
    _failed: dict[str, str]
    _specs: dict[str, McpServerSpec]

    def _emit(self, event: dict[str, Any]) -> None:
        raise NotImplementedError

    def _redact(self, spec: McpServerSpec, text: str) -> str:
        raise NotImplementedError

    def resources_for(self, role_code: str) -> list[McpResource]:
        if role_code not in self._role_servers:
            raise McpConfigError(f"未知角色：{role_code!r}")
        allowed: list[McpResource] = []
        for server in self._role_servers[role_code]:
            limit = self._role_resource_limits[(role_code, server)]
            for resource in self._server_resources.get(server, ()):
                if not limit or resource.uri in limit:
                    allowed.append(resource)
        return allowed

    def _deny_resource(
        self, role_code: str, resource: str, ticket_id: object, reason: str
    ) -> NoReturn:
        self._emit(
            {
                "event": "mcp_call_denied",
                "role": role_code,
                "ticket_id": ticket_id,
                "resource": resource,
                "reason": reason,
            }
        )
        raise McpPermissionError(reason)

    def read_resource(
        self,
        role_code: str,
        uri: str,
        *,
        ticket: Mapping[str, Any] | None = None,
        ticket_id: object = None,
    ) -> Mapping[str, Any]:
        if ticket_id is None and isinstance(ticket, Mapping):
            ticket_id = ticket.get("id")
        if role_code not in self._role_servers:
            self._deny_resource(role_code, uri, ticket_id, f"未知角色或未授权 MCP：{role_code!r}")
        match = next((item for item in self.resources_for(role_code) if item.uri == uri), None)
        if match is None:
            self._deny_resource(role_code, uri, ticket_id, f"MCP 资源未授权或不存在：{uri!r}")
        assert match is not None
        if isinstance(ticket, Mapping) and ticket.get("mcp_resources") is not None:
            raw = ticket.get("mcp_resources")
            if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
                self._deny_resource(
                    role_code, uri, ticket_id, "ticket.mcp_resources 必须是 URI 数组"
                )
            allowed = {str(item) for item in raw}
            if uri not in allowed and match.id not in allowed:
                self._deny_resource(role_code, uri, ticket_id, f"ticket 权限边界拒绝读取 {uri!r}")
        connection = self._connections.get(match.server)
        if connection is None:
            reason = self._failed.get(match.server, "MCP server 未启动")
            self._emit(
                {
                    "event": "mcp_resource_failed",
                    "role": role_code,
                    "ticket_id": ticket_id,
                    "resource": match.id,
                    "uri": uri,
                    "server": match.server,
                    "error_kind": "server_unavailable",
                    "reason": reason,
                }
            )
            raise McpStartError(f"MCP server {match.server!r} 不可用：{reason}")
        spec = self._specs[match.server]
        started = time.monotonic()
        try:
            result = connection.read_resource(uri)
        except McpError as exc:
            reason = self._redact(spec, str(exc))
            kind = type(exc).__name__
            if isinstance(exc, (McpTimeoutError, McpCrashError)):
                self._failed[match.server] = reason
                dead = self._connections.pop(match.server, None)
                if dead is not None:
                    with contextlib.suppress(Exception):
                        dead.stop()
                self._emit(
                    {
                        "event": "mcp_server_timeout"
                        if isinstance(exc, McpTimeoutError)
                        else "mcp_server_crashed",
                        "server": match.server,
                        "resource": match.id,
                        "reason": reason,
                    }
                )
            self._emit(
                {
                    "event": "mcp_resource_failed",
                    "role": role_code,
                    "ticket_id": ticket_id,
                    "resource": match.id,
                    "uri": uri,
                    "server": match.server,
                    "error_kind": kind,
                    "reason": reason,
                }
            )
            raise
        self._emit(
            {
                "event": "mcp_resource_read",
                "role": role_code,
                "ticket_id": ticket_id,
                "resource": match.id,
                "uri": uri,
                "server": match.server,
                "ok": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        )
        return result
