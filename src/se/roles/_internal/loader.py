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

from ...config import Config, _resolve_cli_model, load_config

#: The eight role codes are fixed and lower-case (D-041 / D-105); sorted like the dirs.
ROLE_CODES: tuple[str, ...] = (
    "architect",
    "coder",
    "evaluator",
    "fixer",
    "planner",
    "pm",
    "reviewer",
    "tester",
)

_ROLE_FILES = ("role.yaml", "prompt.md", "output.schema.json")

_TOP_LEVEL_FIELDS = frozenset(
    {"executor", "harness", "model", "capabilities", "inputs", "outputs", "skills"}
)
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
        "goal",
        "design",
        "task",
        "test",
        "review",
        "evaluation_review",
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


def _default_roles_root(config: Config) -> Path:
    configured = Path(config.paths.roles_dir)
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
    """Validate the direct executor's model; CLI roles use central config."""
    if not isinstance(value, Mapping):
        raise _fail(role, f"model 必须是映射，当前为 {value!r}")
    unknown = sorted(set(value) - {"direct", "cli"})
    if unknown:
        raise _fail(role, "model 含未知字段：" + "、".join(unknown))
    expected = _MODEL_BRANCH[executor]
    other = "cli"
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
        skill_file = root.parent / "skills" / name / "SKILL.md"
        if not skill_file.is_file():
            raise _fail(role, f"skills 引用了不存在的技能 {name!r}（缺 {skill_file}）")
        names.append(name)
    return tuple(names)


def _parse_role(
    code: str,
    root: Path,
    default_harness: Any,
    config: Config,
    require_cli_model: bool,
) -> Role:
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

    harness = _parse_harness(code, executor, data, default_harness)
    if executor == "cli":
        if "model" in data:
            raise _fail(
                code,
                "cli 角色不得声明 model；模型只来自中心配置 [harness.claude_models] / [model].name",
            )
        if harness is None:
            raise _fail(code, "cli 角色缺少 harness")
        try:
            model = _resolve_cli_model(config, harness)
        except ValueError as exc:
            if require_cli_model:
                raise _fail(code, str(exc)) from exc
            model = ""
    else:
        model = _parse_model(code, executor, data.get("model"))
    capabilities = _parse_capabilities(code, executor, data.get("capabilities", []))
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
    )


def load_roles(
    *,
    root: str | Path | None = None,
    default_harness: Any = _UNSET,
    config: Config | None = None,
    _require_cli_model: bool = True,
) -> dict[str, Role]:
    """Scan ``roles/`` and return validated roles keyed by code.

    ``root`` defaults to ``paths.roles_dir`` and ``default_harness`` to
    ``harness.default`` from ``se.toml`` (spec-infra §1.3). Passing
    ``default_harness=None`` explicitly disables the fallback, so a ``cli``
    role that omits ``harness`` is rejected.
    """
    config = config if config is not None else load_config()
    root_path = Path(root) if root is not None else _default_roles_root(config)
    if default_harness is _UNSET:
        default_harness = config.harness.default
    if default_harness is not None and not isinstance(default_harness, str):
        raise TypeError(f"default_harness 必须是字符串或 None，当前为 {default_harness!r}")
    if not root_path.is_dir():
        raise FileNotFoundError(f"角色目录不存在：{root_path}")

    found = sorted(path.name for path in root_path.iterdir() if path.is_dir())
    if found != list(ROLE_CODES):
        raise ValueError(f"roles/ 必须恰好包含 {', '.join(ROLE_CODES)}；实际：{', '.join(found)}")
    return {
        code: _parse_role(code, root_path, default_harness, config, _require_cli_model)
        for code in ROLE_CODES
    }
