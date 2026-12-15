"""Strict loader for ``roles/<role>/`` definitions (#23).

Scanning happens at startup (D-041): unknown fields, unknown enum values, and
invalid executor / harness / model combinations raise ``ValueError`` before any
ticket is dispatched (D-058). The public API is :func:`load_roles` through
``se.roles``; parsing helpers stay internal (D-080).
"""

from __future__ import annotations

import dataclasses
import json
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from ...config import load_config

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
    {"executor", "harness", "model", "capabilities", "inputs", "outputs", "skills"}
)
_VARIANT_FIELDS = _TOP_LEVEL_FIELDS | {"extends", "version", "prompt_mode", "min_se_version"}
_PROMPT_MODES = frozenset({"replace", "append"})
_VARIANT_CODE_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[A-Za-z0-9.-]+)?$")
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
    """Validated view of one ``roles/<role>/`` or role-variant directory."""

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
    extends: str | None = None
    version: str | None = None

    def to_manifest(self) -> dict[str, Any]:
        """Serialize into the frozen ``manifest.json.roles[]`` entry (D-075)."""
        entry: dict[str, Any] = {
            "role": self.code,
            "model": self.model,
            "executor": self.executor,
            "capabilities": list(self.capabilities),
        }
        if self.harness is not None:
            entry["harness"] = self.harness
        if self.extends is not None:
            entry["extends"] = self.extends
        if self.version is not None:
            entry["version"] = self.version
        return entry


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
        skill_file = root.parent / "skills" / name / "SKILL.md"
        if not skill_file.is_file():
            raise _fail(role, f"skills 引用了不存在的技能 {name!r}（缺 {skill_file}）")
        names.append(name)
    return tuple(names)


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


def _parse_semver(role: str, label: str, value: Any) -> tuple[int, int, int]:
    raw = _require_str(role, label, value)
    match = _SEMVER_RE.fullmatch(raw)
    if match is None:
        raise _fail(role, f"{label} 必须是 SemVer（如 1.0.0），当前为 {raw!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _current_se_version() -> tuple[int, int, int]:
    pyproject = _SOURCE_ROOT / "pyproject.toml"
    if not pyproject.is_file():
        return (0, 1, 0)
    ver = str(tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"])
    match = _SEMVER_RE.fullmatch(ver)
    return (int(match[1]), int(match[2]), int(match[3])) if match else (0, 1, 0)


def _resolve_variants_root(configured: str | Path) -> Path:
    raw = Path(configured)
    if raw.is_absolute():
        return raw
    cwd_candidate = Path.cwd() / raw
    return cwd_candidate if cwd_candidate.exists() else _SOURCE_ROOT / raw


def _parse_variant(
    code: str,
    directory: Path,
    base_roles: Mapping[str, Role],
    base_root: Path,
    default_harness: Any,
) -> Role:
    yaml_path = directory / "role.yaml"
    if not yaml_path.is_file():
        raise ValueError(f"roles/{code}/ 缺少 role.yaml")
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, Mapping):
        raise _fail(code, "顶层必须是映射")
    unknown = sorted(set(data) - _VARIANT_FIELDS)
    if unknown:
        raise _fail(code, "未知字段：" + "、".join(unknown))

    extends = _require_str(code, "extends", data.get("extends"))
    if extends not in base_roles:
        raise _fail(code, f"extends 必须指向基础七角色之一，当前为 {extends!r}")
    base = base_roles[extends]

    _parse_semver(code, "version", data.get("version"))
    version = str(data["version"])
    if "min_se_version" in data:
        min_ver = _parse_semver(code, "min_se_version", data["min_se_version"])
        if _current_se_version() < min_ver:
            raise _fail(code, f"需要更高版本 SE >= {data['min_se_version']}")
    prompt_mode = data.get("prompt_mode", "replace")
    if prompt_mode not in _PROMPT_MODES:
        raise _fail(code, f"prompt_mode 只能是 replace 或 append，当前为 {prompt_mode!r}")

    executor = data.get("executor", base.executor)
    if executor not in _EXECUTORS:
        raise _fail(code, f"executor 必须是 cli 或 direct，当前为 {executor!r}")
    if executor != base.executor:
        raise _fail(
            code,
            f"变体不得变更基础角色 {extends!r} 的 executor（{base.executor!r} -> {executor!r}）",
        )
    assert isinstance(executor, str)

    model = _parse_model(code, executor, data["model"]) if "model" in data else base.model
    harness = _parse_harness(code, executor, data, base.harness or default_harness)
    capabilities = (
        _parse_capabilities(code, executor, data["capabilities"])
        if "capabilities" in data
        else base.capabilities
    )
    inputs = _parse_inputs(code, data["inputs"]) if "inputs" in data else base.inputs
    outputs = _parse_outputs(code, data["outputs"]) if "outputs" in data else base.outputs
    skills = _parse_skills(code, data["skills"], base_root) if "skills" in data else base.skills

    prompt_file = directory / "prompt.md"
    if prompt_file.is_file():
        variant_prompt = prompt_file.read_text(encoding="utf-8-sig")
        if not variant_prompt.strip():
            raise _fail(code, "prompt.md 不能为空")
        prompt = (
            f"{base.prompt.rstrip()}\n\n{variant_prompt.strip()}\n"
            if prompt_mode == "append"
            else variant_prompt
        )
    elif prompt_mode == "append":
        raise _fail(code, "prompt_mode: append 需要同目录存在 prompt.md")
    else:
        prompt = base.prompt

    schema_file = directory / "output.schema.json"
    if schema_file.is_file():
        try:
            schema = json.loads(schema_file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise _fail(code, f"output.schema.json 不是合法 JSON：{exc}") from exc
        if not isinstance(schema, Mapping):
            raise _fail(code, "output.schema.json 顶层必须是对象")
    else:
        schema = base.output_schema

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
        extends=extends,
        version=version,
    )


def _load_variants(
    variants_root: Path,
    enabled: tuple[str, ...],
    base_roles: Mapping[str, Role],
    base_root: Path,
    default_harness: Any,
) -> dict[str, Role]:
    if not variants_root.is_dir():
        raise FileNotFoundError(f"角色变体目录不存在：{variants_root}")
    subdirs: dict[str, Path] = {}
    for entry in sorted(variants_root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if _VARIANT_CODE_RE.fullmatch(entry.name) is None:
            raise ValueError(f"角色变体目录名不合法：{entry.name!r}")
        if entry.name in ROLE_CODES:
            raise ValueError(f"角色变体 {entry.name!r} 不得与基础角色重名")
        subdirs[entry.name] = entry

    targets: list[str]
    if enabled:
        seen: set[str] = set()
        for name in enabled:
            if name in seen:
                raise ValueError(f"roles.enabled 含重复变体：{name!r}")
            if name not in subdirs:
                raise ValueError(f"启用的角色变体 {name!r} 在 {variants_root} 中不存在")
            seen.add(name)
        targets = list(enabled)
    else:
        targets = sorted(subdirs)
    return {
        code: _parse_variant(code, subdirs[code], base_roles, base_root, default_harness)
        for code in targets
    }


def load_roles(
    *,
    root: str | Path | None = None,
    default_harness: Any = _UNSET,
    variants_root: Any = _UNSET,
    enabled_variants: Any = _UNSET,
) -> dict[str, Role]:
    """Scan ``roles/`` (and optional variants) and return validated roles keyed by code.

    ``root`` defaults to ``paths.roles_dir`` and ``default_harness`` to
    ``harness.default`` from ``se.toml`` (spec-infra §1.3). Passing
    ``default_harness=None`` explicitly disables the fallback, so a ``cli``
    role that omits ``harness`` is rejected. Variants are opt-in via
    ``variants_root`` or ``se.toml`` ``[roles]`` (D-105 / D-106).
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
    roles = {code: _parse_role(code, root_path, default_harness) for code in ROLE_CODES}

    raw_variants = config.roles.variants_dir if variants_root is _UNSET else variants_root
    raw_enabled = (
        config.roles.enabled if enabled_variants is _UNSET else tuple(enabled_variants or ())
    )
    if raw_enabled and raw_variants is None:
        raise ValueError("启用角色变体时必须指定 variants_root / roles.variants_dir")
    if raw_variants is not None:
        if not isinstance(raw_variants, (str, Path)):
            raise TypeError(f"variants_root 必须是路径或字符串，当前为 {raw_variants!r}")
        resolved_variants = _resolve_variants_root(raw_variants)
        roles.update(
            _load_variants(resolved_variants, tuple(raw_enabled), roles, root_path, default_harness)
        )
    return roles
