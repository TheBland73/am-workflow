"""Line-delimited JSON-RPC MCP client over a local stdio child (D-108)."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Mapping
from typing import Any

from .config import (
    PROTOCOL_VERSION,
    McpConfigError,
    McpCrashError,
    McpProtocolError,
    McpServerSpec,
    McpStartError,
    McpTimeoutError,
    McpResource,
    McpTool,
    McpVersionError,
    _ADAPTERS,
    _TOOL_RE,
)


def _popen_kwargs() -> dict[str, Any]:
    return {} if sys.platform == "win32" else {"start_new_session": True}


def _win_assign_job(pid: int) -> int | None:
    """Bind the server process to a Windows job object so the tree can be reaped."""
    if sys.platform != "win32":
        return None
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    handle = kernel32.OpenProcess(0x0100 | 0x0001, False, pid)
    if not handle:
        kernel32.CloseHandle(ctypes.c_void_p(job))
        return None
    try:
        assigned = bool(kernel32.AssignProcessToJobObject(ctypes.c_void_p(job), handle))
    finally:
        kernel32.CloseHandle(handle)
    if not assigned:
        kernel32.CloseHandle(ctypes.c_void_p(job))
        return None
    return int(job)


def _win_kill_job(job: int) -> None:
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.TerminateJobObject(ctypes.c_void_p(job), 1)
    kernel32.CloseHandle(ctypes.c_void_p(job))


def _kill_tree(process: subprocess.Popen[str]) -> None:
    """Kill the server process and its descendants, cross-platform."""
    if sys.platform == "win32":
        try:
            import psutil

            parent = psutil.Process(process.pid)
            victims = parent.children(recursive=True) + [parent]
            for victim in victims:
                with contextlib.suppress(psutil.Error):
                    victim.kill()
        except Exception:
            with contextlib.suppress(OSError):
                process.kill()
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    if process.poll() is None:
        with contextlib.suppress(OSError):
            process.kill()


class _StdioConnection:
    """Minimal line-delimited JSON-RPC MCP client over a child's stdio."""

    def __init__(self, spec: McpServerSpec) -> None:
        self.spec = spec
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._next_id = 0
        self._job: int | None = None
        self._pid: int | None = None
        self._stopping = False
        self._dead = False
        self._secrets: tuple[str, ...] = ()
        self._stderr_tail: deque[str] = deque(maxlen=20)

    @property
    def pid(self) -> int | None:
        return self._pid

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and not self._dead

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return text

    def _stderr_text(self) -> str:
        return " | ".join(self._stderr_tail)[-500:]

    def _read_stdout(self) -> None:
        proc = self._proc
        stream = proc.stdout if proc is not None else None
        if stream is None:
            self._lines.put(None)
            return
        try:
            for line in stream:
                self._lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._lines.put(None)

    def _read_stderr(self) -> None:
        proc = self._proc
        stream = proc.stderr if proc is not None else None
        if stream is None:
            return
        try:
            for line in stream:
                self._stderr_tail.append(self._redact(line.rstrip("\r\n")))
        except (OSError, ValueError):
            pass

    def start(self) -> None:
        env = dict(os.environ)
        secrets: list[str] = []
        for key, var in self.spec.env:
            value = os.environ.get(var)
            if value is None:
                raise McpConfigError(f"MCP server {self.spec.name!r} 缺少环境变量 {var!r}")
            env[key] = value
            secrets.append(value)
        self._secrets = tuple(secret for secret in secrets if secret)
        try:
            self._proc = subprocess.Popen(
                list(self.spec.command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **_popen_kwargs(),
            )
        except OSError as exc:
            raise McpStartError(f"MCP server {self.spec.name!r} 启动失败：{exc}") from exc
        self._pid = self._proc.pid
        self._job = _win_assign_job(self._pid)
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            result = self._request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "se", "version": "1.0"},
                },
                timeout_s=self.spec.timeout_s,
            )
            info = result.get("serverInfo") if isinstance(result, Mapping) else None
            actual = info.get("version") if isinstance(info, Mapping) else None
            if actual != self.spec.version:
                raise McpVersionError(
                    f"MCP server {self.spec.name!r} 版本锁定失败：期望 {self.spec.version!r}，"
                    f"实际 {actual!r}"
                )
            self._notify("notifications/initialized", {})
        except BaseException:
            self._kill_and_reap()
            raise

    def _write(self, payload: Mapping[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise McpCrashError(f"MCP server {self.spec.name!r} 已退出：{self._stderr_text()}")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self._dead = True
            raise McpCrashError(
                f"MCP server {self.spec.name!r} 已退出：{self._stderr_text()}"
            ) from exc

    def _notify(self, method: str, params: Mapping[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: Mapping[str, Any], *, timeout_s: float) -> Any:
        self._next_id += 1
        request_id = self._next_id
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._dead = True
                self._kill_and_reap()
                raise McpTimeoutError(
                    f"MCP server {self.spec.name!r} 超时：{method} 超过 {timeout_s}s"
                )
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                self._dead = True
                self._kill_and_reap()
                raise McpTimeoutError(
                    f"MCP server {self.spec.name!r} 超时：{method} 超过 {timeout_s}s"
                ) from None
            if line is None:
                self._dead = True
                self._kill_and_reap()
                raise McpCrashError(
                    f"MCP server {self.spec.name!r} 意外退出：{self._stderr_text()}"
                )
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, Mapping) or message.get("id") != request_id:
                continue
            if "error" in message:
                error = message["error"]
                raise McpProtocolError(
                    f"MCP server {self.spec.name!r} 的 {method} 返回错误："
                    f"{self._redact(str(error))}"
                )
            return message.get("result")

    def list_tools(self) -> list[McpTool]:
        result = self._request("tools/list", {}, timeout_s=self.spec.timeout_s)
        raw = result.get("tools") if isinstance(result, Mapping) else None
        if not isinstance(raw, list):
            raise McpProtocolError(f"MCP server {self.spec.name!r} 的 tools/list 响应非法")
        tools: list[McpTool] = []
        for item in raw:
            if not isinstance(item, Mapping):
                raise McpProtocolError(f"MCP server {self.spec.name!r} 返回了非法工具定义")
            name = item.get("name")
            if not isinstance(name, str) or not _TOOL_RE.fullmatch(name):
                raise McpProtocolError(f"MCP server {self.spec.name!r} 返回了非法工具名 {name!r}")
            description = item.get("description", "")
            schema = item.get("inputSchema", {})
            tools.append(
                McpTool(
                    server=self.spec.name,
                    name=name,
                    description=description if isinstance(description, str) else "",
                    input_schema=schema if isinstance(schema, Mapping) else {},
                )
            )
        return tools

    def call_tool(self, name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        result = self._request(
            "tools/call",
            {"name": name, "arguments": dict(arguments)},
            timeout_s=self.spec.timeout_s,
        )
        if not isinstance(result, Mapping):
            raise McpProtocolError(f"MCP 工具 {self.spec.name}.{name} 的响应非法")
        return result

    def list_resources(self) -> list[McpResource]:
        result = self._request("resources/list", {}, timeout_s=self.spec.timeout_s)
        raw = result.get("resources", []) if isinstance(result, Mapping) else None
        if not isinstance(raw, list):
            raise McpProtocolError(f"MCP server {self.spec.name!r} 的 resources/list 响应非法")
        resources: list[McpResource] = []
        for item in raw:
            if not isinstance(item, Mapping):
                raise McpProtocolError(f"MCP server {self.spec.name!r} 返回了非法资源定义")
            uri = item.get("uri")
            if not isinstance(uri, str) or not uri:
                raise McpProtocolError(f"MCP server {self.spec.name!r} 返回了非法资源 URI {uri!r}")
            resources.append(
                McpResource(
                    server=self.spec.name,
                    uri=uri,
                    name=str(item.get("name", "")),
                    description=str(item.get("description", "")),
                    mime_type=str(item.get("mimeType", "")),
                )
            )
        return resources

    def read_resource(self, uri: str) -> Mapping[str, Any]:
        result = self._request("resources/read", {"uri": uri}, timeout_s=self.spec.timeout_s)
        if not isinstance(result, Mapping):
            raise McpProtocolError(f"MCP 资源 {self.spec.name}#{uri} 的响应非法")
        return result

    def ping(self) -> None:
        self._request("ping", {}, timeout_s=min(self.spec.timeout_s, 5.0))

    def stop(self) -> None:
        self._stopping = True
        self._kill_and_reap()

    def _kill_and_reap(self) -> None:
        proc = self._proc
        if proc is None:
            return
        if self._job is not None:
            _win_kill_job(self._job)
            self._job = None
        else:
            _kill_tree(proc)
        with contextlib.suppress(OSError, ValueError):
            if proc.stdin is not None:
                proc.stdin.close()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=2.0)
        with contextlib.suppress(OSError):
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()


_ADAPTERS["stdio"] = lambda spec: _StdioConnection(spec)
