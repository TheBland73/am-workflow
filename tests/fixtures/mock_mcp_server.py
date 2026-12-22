#!/usr/bin/env python3
"""Local stdio MCP server used by the #143 offline tests.

Implements the minimum JSON-RPC 2.0 / MCP handshake, ``tools/list`` and
``tools/call`` over newline-delimited messages. Modes (``--mode`` or
``MOCK_MCP_MODE``) simulate startup failure, version mismatch, slow init, tool
errors, timeouts and mid-call crashes without any network access.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _schema(properties: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties or {}}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "echo",
        "description": "echo text",
        "inputSchema": _schema({"text": {"type": "string"}}),
    },
    {"name": "add", "description": "add numbers", "inputSchema": _schema()},
    {"name": "fail", "description": "return isError", "inputSchema": _schema()},
    {"name": "slow", "description": "hang", "inputSchema": _schema()},
    {"name": "crash", "description": "exit mid-call", "inputSchema": _schema()},
    {"name": "crash_with_secret", "description": "exit mid-call", "inputSchema": _schema()},
    {"name": "env_echo", "description": "echo env", "inputSchema": _schema()},
]


def _call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "echo":
        return {"content": [{"type": "text", "text": str(arguments.get("text", ""))}]}
    if name == "add":
        return {
            "content": [
                {"type": "text", "text": str(arguments.get("a", 0) + arguments.get("b", 0))}
            ]
        }
    if name == "fail":
        return {"content": [{"type": "text", "text": "boom"}], "isError": True}
    if name == "slow":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        pid_file = os.environ.get("MOCK_MCP_CHILD_PID_FILE")
        if pid_file:
            Path(pid_file).write_text(str(child.pid), encoding="utf-8")
        time.sleep(30)
        return {"content": [{"type": "text", "text": "done"}]}
    if name == "crash":
        os._exit(1)
    if name == "crash_with_secret":
        sys.stderr.write(os.environ.get("MOCK_TOKEN", "") + "\n")
        sys.stderr.flush()
        os._exit(1)
    if name == "env_echo":
        return {
            "content": [
                {"type": "text", "text": os.environ.get(str(arguments.get("name", "")), "")}
            ]
        }
    raise KeyError(name)


def _mode() -> str:
    argv = sys.argv[1:]
    for index, item in enumerate(argv):
        if item == "--mode" and index + 1 < len(argv):
            return argv[index + 1]
    return os.environ.get("MOCK_MCP_MODE", "normal")


def main() -> int:
    mode = _mode()
    if mode == "fail_start":
        sys.stderr.write("mock mcp failed to start\n")
        sys.stderr.flush()
        return 1
    if mode == "hang_init":
        time.sleep(60)
        return 0
    version = "9.9.9" if mode == "bad_version" else "1.0.0"
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}, "resources": {}},
                        "serverInfo": {"name": "mock-mcp", "version": version},
                    },
                }
            )
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": request_id, "result": {}})
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        elif method == "resources/list":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "resources": [
                            {
                                "uri": "mock://echo",
                                "name": "echo-resource",
                                "description": "mock resource",
                                "mimeType": "text/plain",
                            }
                        ]
                    },
                }
            )
        elif method == "resources/read":
            uri = str((message.get("params") or {}).get("uri", ""))
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "text/plain",
                                "text": os.environ.get("MOCK_TOKEN", "mock-resource"),
                            }
                        ]
                    },
                }
            )
        elif method == "tools/call":
            params = message.get("params") or {}
            try:
                result = _call(str(params.get("name")), dict(params.get("arguments") or {}))
            except KeyError:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32601, "message": "unknown tool"},
                    }
                )
                continue
            _send({"jsonrpc": "2.0", "id": request_id, "result": result})
        elif request_id is not None:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"unknown method {method}"},
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
