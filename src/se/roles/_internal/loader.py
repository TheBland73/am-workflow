"""Strict loader for ``roles/<role>/`` definitions (#23).

Scanning happens at startup (D-041): unknown fields, unknown enum values, and
invalid executor / harness / model combinations raise ``ValueError`` before any
ticket is dispatched (D-058). The public API is :func:`load_roles` through
``se.roles``; parsing helpers stay internal (D-080).
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from ...config import load_config
from ...mcp import (
    McpConfigError,
    McpServerSpec,
    parse_mcp_server,
    validate_skill_name,
)

#: The seven role codes are fixed and lower-case (D-041); sorted like the dirs.
ROLE_CODES: tuple[str, ...] = (
    "architect",
    "coder",
    "fixer",
    "planner",
    "pm",
    "reviewer",
    "tester",
)

_ROLE_FILES = ("role.yaml", "prompt.md", "output.schema.json")

_TOP_LEVEL_FIELDS = frozenset(
    {"executor", "harness", "model", "capabilities", "inputs", "outputs", "skills", "mcp"}
)
_MCP_FIELDS = frozenset({"servers"})
_EXECUTORS = frozenset({"cli", "direct"})
_MODEL_BRANCH = {"cli": "cli", "direct": "direct"}

_CAPABILITY_WORDS = frozenset({"fs:read", "fs:write", "shell", "network"})
_MCP_PREFIX = "mcp:"

_INPUT_SLICES = frozenset(
    {
        "ticket",
        "design_section",
        "test_cases",
        "discussion_transcript",
        "prior_diff",
        "prior_evidence",
        "upstream",
        "diff",
    }
)
_INPUT_FIELDS = frozenset({"name", "optional", "only_for", "mode"})
_TICKET_KINDS = frozenset({"coding", "test-code", "doc", "discussion"})
_MODES = frozenset({"rework"})

_OUTPUT_TYPES = frozenset(
    {
        "proposal",
        "requirement",
        "spec",
        "design",
        "task",
        "test",
        "review",
        "changelog",
        "discussion_summary",
    }
)
#: Code-generated artifacts are never claimed by a role (D-041).
_CODE_GENERATED_OUTPUTS = frozenset({"changelog", "discussion_summary"})

_UNSET = object()

#: ``loader.py`` -> ``src/se/roles/_internal``; four parents up is the checkout
#: root that holds ``roles/`` (the same source-tree assumption as
#: ``se._version_from_pyproject``). A relative ``paths.roles_dir`` is resolved
#: here rather than against ``cwd``: ``uv run --project <repo>`` may run ``se``
#: from an ephemeral working directory (e.g. a verify harness), while ``roles/``
#: is repository data.
_SOURCE_ROOT = Path(__file__).resolve().parents[4]


def _default_roles_root() -> Path:
    configured = Path(load_config().paths.roles_dir)
    return configured if configured.is_absolute() else _SOURCE_ROOT / configured


@dataclasses.dataclass(frozen=True, slots=True)
class InputSlice:
    """One declared input slice (D-041 / G-46)."""

    name: str
    optional: bool = False
    only_for: str | None = None
    mode: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Role:
    """Validated view of one ``roles/<role>/`` directory."""

    code: str
    executor: str
    harness: str | None
    model: str
    capabilities: tuple[str, ...]
    inputs: tuple[InputSlice, ...]
    outputs: tuple[str, ...]
    skills: tuple[str, ...]
    prompt: str
    output_schema: Mapping[str, Any]
    mcp: tuple[McpServerSpec, ...] = ()


def _fail(role: str, message: str) -> ValueError:
    return ValueError(f"roles/{role}/role.yaml 校验失败：{message}")


def _require_str(role: str, label: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(role, f"{label} 必须是非空字符串，当前为 {value!r}")
    return value


def _require_list(role: str, label: str, value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise _fail(role, f"{label} 必须是数组，当前为 {value!r}")
    return value


def _parse_model(role: str, executor: str, value: Any) -> str:
    if not isinstance(value, Mapping):
        raise _fail(role, f"model 必须是映射，当前为 {value!r}")
    unknown = sorted(set(value) - {"direct", "cli"})
    if unknown:
        raise _fail(role, "model 含未知字段：" + "、".join(unknown))
    expected = _MODEL_BRANCH[executor]
    other = "cli" if expected == "direct" else "direct"
    if other in value:
        raise _fail(role, f"executor: {executor} 的角色不得声明 model.{other}")
    if expected not in value:
        raise _fail(role, f"executor: {executor} 的角色必须声明 model.{expected}")
    return _require_str(role, f"model.{expected}", value[expected])


def _parse_harness(
    role: str, executor: str, data: Mapping[str, Any], default_harness: Any
) -> str | None:
    if executor == "direct":
        if "harness" in data:
            raise _fail(role, "direct 角色不得声明 harness")
        return None
    if "harness" in data:
        return _require_str(role, "harness", data["harness"])
    if default_harness is None:
        raise _fail(role, "cli 角色必须声明 harness，或提供 default_harness")
    return _require_str(role, "default_harness", default_harness)


def _parse_capabilities(role: str, executor: str, value: Any) -> tuple[str, ...]:
    items = _require_list(role, "capabilities", value)
    for item in items:
        word = _require_str(role, "capabilities[]", item)
        if word.startswith(_MCP_PREFIX):
            if not word[len(_MCP_PREFIX) :]:
                raise _fail(role, f"能力 {word!r} 缺少 MCP 名称")
        elif word not in _CAPABILITY_WORDS:
            raise _fail(role, f"未知能力 {word!r}")
    if executor == "direct" and items:
        raise _fail(role, "direct 角色的 capabilities 必须为 []")
    return tuple(items)


def _parse_inputs(role: str, value: Any) -> tuple[InputSlice, ...]:
    if value is None:
        raise _fail(role, "缺少必填字段 inputs")
    items = _require_list(role, "inputs", value)
    parsed: list[InputSlice] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise _fail(role, f"inputs[] 必须是映射，当前为 {item!r}")
        unknown = sorted(set(item) - _INPUT_FIELDS)
        if unknown:
            raise _fail(role, "inputs[] 含未知字段：" + "、".join(unknown))
        name = _require_str(role, "inputs[].name", item.get("name"))
        if name not in _INPUT_SLICES:
            raise _fail(role, f"未知输入切片 {name!r}")
        if name in seen:
            raise _fail(role, f"输入切片 {name!r} 重复声明")
        seen.add(name)
        optional = item.get("optional", False)
        if not isinstance(optional, bool):
            raise _fail(role, f"inputs[{name}].optional 必须是布尔值，当前为 {optional!r}")
        only_for = item.get("only_for")
        if only_for is not None and only_for not in _TICKET_KINDS:
            raise _fail(role, f"inputs[{name}].only_for 未知票型 {only_for!r}")
        mode = item.get("mode")
        if mode is not None and mode not in _MODES:
            raise _fail(role, f"inputs[{name}].mode 未知模式 {mode!r}")
        parsed.append(InputSlice(name=name, optional=optional, only_for=only_for, mode=mode))
    return tuple(parsed)


def _parse_outputs(role: str, value: Any) -> tuple[str, ...]:
    if value is None:
        raise _fail(role, "缺少必填字段 outputs")
    items = _require_list(role, "outputs", value)
    parsed: list[str] = []
    for item in items:
        word = _require_str(role, "outputs[]", item)
        if word not in _OUTPUT_TYPES:
            raise _fail(role, f"未知产物类型 {word!r}")
        if word in _CODE_GENERATED_OUTPUTS:
            raise _fail(role, f"产物类型 {word!r} 由代码生成，不归任何角色")
        parsed.append(word)
    return tuple(parsed)


def _parse_skills(role: str, value: Any, root: Path) -> tuple[str, ...]:
    items = _require_list(role, "skills", value)
    names: list[str] = []
    for item in items:
        name = _require_str(role, "skills[]", item)
        try:
            validate_skill_name(name)
        except McpConfigError as exc:
            raise _fail(role, str(exc)) from exc
        skill_file = root.parent / "skills" / name / "SKILL.md"
        if not skill_file.is_file():
            raise _fail(role, f"skills 引用了不存在的技能 {name!r}（缺 {skill_file}）")
        names.append(name)
    return tuple(names)


def _parse_mcp(role: str, value: Any, capabilities: tuple[str, ...]) -> tuple[McpServerSpec, ...]:
    """Parse ``role.yaml.mcp`` and enforce explicit capability authorization (#143)."""
    if value is None:
        servers: list[McpServerSpec] = []
    else:
        if not isinstance(value, Mapping):
            raise _fail(role, f"mcp 必须是映射，当前为 {value!r}")
        unknown = sorted(set(value) - _MCP_FIELDS)
        if unknown:
            raise _fail(role, "mcp 含未知字段：" + "、".join(unknown))
        raw = value.get("servers", [])
        if not isinstance(raw, list):
            raise _fail(role, f"mcp.servers 必须是数组，当前为 {raw!r}")
        servers = []
        seen: set[str] = set()
        for item in raw:
            try:
                spec = parse_mcp_server(item)
            except McpConfigError as exc:
                raise _fail(role, f"MCP 配置非法：{exc}") from exc
            if spec.name in seen:
                raise _fail(role, f"MCP server {spec.name!r} 重复声明")
            seen.add(spec.name)
            servers.append(spec)
    granted = {word[len(_MCP_PREFIX) :] for word in capabilities if word.startswith(_MCP_PREFIX)}
    configured = {spec.name for spec in servers}
    unknown_servers = sorted(granted - configured)
    if unknown_servers:
        raise _fail(
            role,
            "capabilities 引用了未配置或未授权的 MCP server："
            + "、".join(f"mcp:{name}" for name in unknown_servers),
        )
    unauthorized = sorted(configured - granted)
    if unauthorized:
        raise _fail(
            role,
            "MCP server 未授权："
            + "、".join(unauthorized)
            + "（需在 capabilities 中显式声明 mcp:<name>）",
        )
    return tuple(servers)


def _parse_role(code: str, root: Path, default_harness: Any) -> Role:
    directory = root / code
    for filename in _ROLE_FILES:
        if not (directory / filename).is_file():
            raise ValueError(f"roles/{code}/ 缺少 {filename}")
    data = yaml.safe_load((directory / "role.yaml").read_text(encoding="utf-8-sig"))
    if not isinstance(data, Mapping):
        raise _fail(code, "顶层必须是映射")
    unknown = sorted(set(data) - _TOP_LEVEL_FIELDS)
    if unknown:
        raise _fail(code, "未知字段：" + "、".join(unknown))

    executor = data.get("executor")
    if executor not in _EXECUTORS:
        raise _fail(code, f"executor 必须是 cli 或 direct，当前为 {executor!r}")
    assert isinstance(executor, str)  # narrowed by _EXECUTORS membership

    model = _parse_model(code, executor, data.get("model"))
    harness = _parse_harness(code, executor, data, default_harness)
    capabilities = _parse_capabilities(code, executor, data.get("capabilities", []))
    mcp_servers = _parse_mcp(code, data.get("mcp"), capabilities)
    inputs = _parse_inputs(code, data.get("inputs"))
    outputs = _parse_outputs(code, data.get("outputs"))
    skills = _parse_skills(code, data.get("skills", []), root)

    prompt = (directory / "prompt.md").read_text(encoding="utf-8-sig")
    try:
        schema = json.loads((directory / "output.schema.json").read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise _fail(code, f"output.schema.json 不是合法 JSON：{exc}") from exc
    if not isinstance(schema, Mapping):
        raise _fail(code, "output.schema.json 顶层必须是对象")

    return Role(
        code=code,
        executor=executor,
        harness=harness,
        model=model,
        capabilities=capabilities,
        inputs=inputs,
        outputs=outputs,
        skills=skills,
        prompt=prompt,
        output_schema=schema,
        mcp=mcp_servers,
    )


def load_roles(
    *,
    root: str | Path | None = None,
    default_harness: Any = _UNSET,
) -> dict[str, Role]:
    """Scan ``roles/`` and return validated roles keyed by code.

    ``root`` defaults to ``paths.roles_dir`` and ``default_harness`` to
    ``harness.default`` from ``se.toml`` (spec-infra §1.3). Passing
    ``default_harness=None`` explicitly disables the fallback, so a ``cli``
    role that omits ``harness`` is rejected.
    """
    config = load_config()
    root_path = Path(root) if root is not None else _default_roles_root()
    if default_harness is _UNSET:
        default_harness = config.harness.default
    if default_harness is not None and not isinstance(default_harness, str):
        raise TypeError(f"default_harness 必须是字符串或 None，当前为 {default_harness!r}")
    if not root_path.is_dir():
        raise FileNotFoundError(f"角色目录不存在：{root_path}")

    found = sorted(path.name for path in root_path.iterdir() if path.is_dir())
    if found != list(ROLE_CODES):
        raise ValueError(f"roles/ 必须恰好包含 {', '.join(ROLE_CODES)}；实际：{', '.join(found)}")
    return {code: _parse_role(code, root_path, default_harness) for code in ROLE_CODES}
