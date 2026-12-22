"""MCP configuration contract, adapter registry and tool-name resolution (D-108)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Protocol

#: MCP stdio 传输的协议版本（JSON-RPC 2.0，一行一条消息）。
PROTOCOL_VERSION = "2024-11-05"

#: MCP 工具限定名前缀：``mcp:<server>.<tool>``。
MCP_TOOL_PREFIX = "mcp:"

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_ENV_REF_RE = re.compile(r"^env:([A-Za-z_][A-Za-z0-9_]*)$")
_SERVER_FIELDS = frozenset(
    {
        "name",
        "transport",
        "command",
        "args",
        "version",
        "tools",
        "resources",
        "timeout_s",
        "env",
    }
)
_DEFAULT_TIMEOUT_S = 20.0


class McpError(Exception):
    """MCP 相关错误的基类。"""


class McpConfigError(McpError, ValueError):
    """角色配置 / 授权 / 版本锁定等配置错误。"""


class McpStartError(McpError):
    """MCP server 启动失败或不可用。"""


class McpTimeoutError(McpError):
    """MCP server 请求超过超时上限。"""


class McpCrashError(McpError):
    """MCP server 在调用中途退出。"""


class McpProtocolError(McpError):
    """MCP 协议响应非法或返回 JSON-RPC error。"""


class McpToolError(McpError):
    """MCP 工具返回 ``isError`` 或调用失败。"""


class McpPermissionError(McpError):
    """越过角色 / ticket 权限边界的 MCP 调用。"""


class McpVersionError(McpConfigError):
    """MCP server 报回的版本与版本锁定值不一致。"""


@dataclasses.dataclass(frozen=True, slots=True)
class McpServerSpec:
    """一个已校验的本地 MCP server 声明。"""

    name: str
    transport: str
    command: tuple[str, ...]
    version: str
    tools: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
    timeout_s: float = _DEFAULT_TIMEOUT_S
    #: ``(子进程环境变量名, 宿主环境变量名)``；值只允许 ``env:VAR`` 引用。
    env: tuple[tuple[str, str], ...] = ()

    def public_dict(self) -> dict[str, Any]:
        """Return the secret-free snapshot form (D-108)."""
        return {
            "name": self.name,
            "transport": self.transport,
            "command": list(self.command),
            "version": self.version,
            "tools": list(self.tools),
            "resources": list(self.resources),
            "timeout_s": self.timeout_s,
            "env": {key: f"env:{var}" for key, var in self.env},
        }


@dataclasses.dataclass(frozen=True, slots=True)
class McpTool:
    """发现到的一个 MCP 工具；``id`` 是限定名 ``mcp:<server>.<tool>``。"""

    server: str
    name: str
    description: str = ""
    input_schema: Mapping[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{MCP_TOOL_PREFIX}{self.server}.{self.name}"


@dataclasses.dataclass(frozen=True, slots=True)
class McpResource:
    """发现到的一个 MCP 资源；``id`` 是限定名 ``mcp:<server>#<uri>``。"""

    server: str
    uri: str
    name: str = ""
    description: str = ""
    mime_type: str = ""

    @property
    def id(self) -> str:
        return f"{MCP_TOOL_PREFIX}{self.server}#{self.uri}"


@dataclasses.dataclass(frozen=True, slots=True)
class McpToolResult:
    """一次成功的 MCP 工具调用结果。"""

    server: str
    tool: str
    content: tuple[Mapping[str, Any], ...] = ()

    @property
    def text(self) -> str:
        return "".join(
            str(item.get("text", "")) for item in self.content if isinstance(item, Mapping)
        )


class McpConnection(Protocol):
    """传输适配器产出的连接对象（注册适配器时实现这组方法）。"""

    @property
    def pid(self) -> int | None: ...

    def start(self) -> None: ...

    def list_tools(self) -> list[McpTool]: ...

    def call_tool(self, name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]: ...

    def list_resources(self) -> list[McpResource]: ...

    def read_resource(self, uri: str) -> Mapping[str, Any]: ...

    def ping(self) -> None: ...

    def stop(self) -> None: ...


_ADAPTERS: dict[str, Callable[[McpServerSpec], McpConnection]] = {}


def register_mcp_adapter(
    name: str, factory: Callable[[McpServerSpec], McpConnection], *, replace: bool = False
) -> None:
    """注册一个 MCP 传输适配器；未知传输在角色加载期即被拒绝（D-108）。"""
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise McpConfigError(f"MCP 传输适配器名称非法：{name!r}")
    if not callable(factory):
        raise McpConfigError("MCP 传输适配器工厂必须可调用")
    if name in _ADAPTERS and not replace:
        raise McpConfigError(f"MCP 传输适配器已注册：{name!r}")
    _ADAPTERS[name] = factory


def registered_mcp_adapters() -> tuple[str, ...]:
    """已注册的传输适配器名称（排序后）。"""
    return tuple(sorted(_ADAPTERS))


def _require_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise McpConfigError(f"{label} 必须是非空字符串，当前为 {value!r}")
    return value


def validate_skill_name(name: Any) -> str:
    """Reject skill names that could shadow the reserved MCP/tool namespace."""
    word = _require_str(name, "skills[]")
    if not _NAME_RE.fullmatch(word):
        raise McpConfigError(f"skill 名称 {word!r} 非法（只允许小写字母、数字、- 和 _）")
    return word


def parse_mcp_server(value: Any) -> McpServerSpec:
    """Validate one ``mcp.servers[]`` entry and return its frozen spec."""
    if not isinstance(value, Mapping):
        raise McpConfigError(f"MCP server 必须是映射，当前为 {value!r}")
    unknown = sorted(set(value) - _SERVER_FIELDS)
    if unknown:
        raise McpConfigError("MCP server 含未知字段：" + "、".join(unknown))
    name = _require_str(value.get("name"), "mcp.servers[].name")
    if not _NAME_RE.fullmatch(name):
        raise McpConfigError(f"MCP server 名称 {name!r} 非法（只允许小写字母、数字、- 和 _）")
    transport = value.get("transport", "stdio")
    if not isinstance(transport, str) or transport not in _ADAPTERS:
        registered = "、".join(registered_mcp_adapters()) or "无"
        raise McpConfigError(f"MCP 未注册传输适配器：{transport!r}（已注册：{registered}）")
    command = value.get("command")
    args = value.get("args", [])
    if isinstance(command, str):
        argv = [_require_str(command, "mcp.servers[].command")]
        if not isinstance(args, list) or not all(isinstance(a, str) and a for a in args):
            raise McpConfigError("mcp.servers[].args 必须是非空字符串数组")
        argv.extend(args)
    elif isinstance(command, Sequence) and not isinstance(command, (str, bytes)):
        if args:
            raise McpConfigError("mcp.servers[].args 只能与字符串 command 一起使用")
        if not command or not all(isinstance(a, str) and a.strip() for a in command):
            raise McpConfigError("mcp.servers[].command 必须是非空字符串数组")
        argv = list(command)
    else:
        raise McpConfigError("mcp.servers[].command 必须是非空字符串或字符串数组")
    version = _require_str(value.get("version"), "mcp.servers[].version")
    raw_tools = value.get("tools", [])
    if not isinstance(raw_tools, list):
        raise McpConfigError("mcp.servers[].tools 必须是数组")
    tools: list[str] = []
    for item in raw_tools:
        tool = _require_str(item, "mcp.servers[].tools[]")
        if not _TOOL_RE.fullmatch(tool):
            raise McpConfigError(f"MCP 工具名 {tool!r} 非法")
        if tool in tools:
            raise McpConfigError(f"MCP 工具名 {tool!r} 重复声明")
        tools.append(tool)
    raw_resources = value.get("resources", [])
    if not isinstance(raw_resources, list):
        raise McpConfigError("mcp.servers[].resources 必须是数组")
    resources: list[str] = []
    for item in raw_resources:
        uri = _require_str(item, "mcp.servers[].resources[]")
        if uri in resources:
            raise McpConfigError(f"MCP 资源 URI {uri!r} 重复声明")
        resources.append(uri)
    timeout_s = value.get("timeout_s", _DEFAULT_TIMEOUT_S)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise McpConfigError(f"mcp.servers[].timeout_s 必须是正数，当前为 {timeout_s!r}")
    raw_env = value.get("env", {})
    if not isinstance(raw_env, Mapping):
        raise McpConfigError("mcp.servers[].env 必须是映射")
    env: list[tuple[str, str]] = []
    for key, ref in raw_env.items():
        if not isinstance(key, str) or not key.strip():
            raise McpConfigError(f"MCP 环境变量名非法：{key!r}")
        if not isinstance(ref, str) or not _ENV_REF_RE.fullmatch(ref):
            raise McpConfigError(
                f"MCP 环境变量 {key!r} 的值必须是 env:<VAR> 引用（禁止明文密钥进入角色配置）"
            )
        env.append((key, ref[4:]))
    return McpServerSpec(
        name=name,
        transport=transport,
        command=tuple(argv),
        version=version,
        tools=tuple(tools),
        resources=tuple(resources),
        timeout_s=float(timeout_s),
        env=tuple(env),
    )


def config_snapshot(roles: Mapping[str, Any]) -> dict[str, Any]:
    """Build the secret-free MCP configuration snapshot put into ``manifest.json``."""
    servers: dict[str, McpServerSpec] = {}
    role_map: dict[str, list[str]] = {}
    for code in sorted(roles):
        role = roles[code]
        names: list[str] = []
        for spec in getattr(role, "mcp", ()) or ():
            if not isinstance(spec, McpServerSpec):
                raise McpConfigError(f"角色 {code} 的 MCP 配置不是 McpServerSpec")
            previous = servers.get(spec.name)
            if previous is not None and previous != spec:
                raise McpConfigError(f"MCP server {spec.name!r} 在角色间配置冲突")
            servers[spec.name] = spec
            names.append(spec.name)
        if names:
            role_map[code] = names
    ordered = sorted(servers)
    return {
        "protocol_version": PROTOCOL_VERSION,
        "servers": [servers[name].public_dict() for name in ordered],
        "versions": {name: servers[name].version for name in ordered},
        "roles": role_map,
    }


def resolve_tool_reference(
    reference: str,
    *,
    skills: Iterable[str] = (),
    mcp_tools: Iterable[str] = (),
    builtin_tools: Iterable[str] = (),
) -> tuple[str, str]:
    """Resolve a tool reference by the documented priority rule (ADR-143 §5).

    Explicit ``mcp:`` / ``skill:`` references only hit their own namespace. Bare
    names resolve ``builtin > skill > unique MCP tool``; an ambiguous bare MCP
    name is rejected instead of guessing.
    """
    word = _require_str(reference, "tool")
    skill_set = set(skills)
    mcp_set = set(mcp_tools)
    builtin_set = set(builtin_tools)
    if word.startswith(MCP_TOOL_PREFIX):
        if word in mcp_set:
            return ("mcp", word)
        raise McpPermissionError(f"MCP 工具未授权或不存在：{word!r}")
    if word.startswith("skill:"):
        name = word[len("skill:") :]
        if name in skill_set:
            return ("skill", name)
        raise McpPermissionError(f"未知 skill：{word!r}")
    if word in builtin_set:
        return ("builtin", word)
    if word in skill_set:
        return ("skill", word)
    matches = [item for item in mcp_set if item.rsplit(".", 1)[-1] == word]
    if len(matches) == 1:
        return ("mcp", matches[0])
    if len(matches) > 1:
        raise McpConfigError(
            f"工具名 {word!r} 在多台 MCP server 间存在命名冲突，请使用 mcp:<server>.<tool>"
        )
    raise McpPermissionError(f"未知工具：{word!r}")
