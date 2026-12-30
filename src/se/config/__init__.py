"""配置领域包（G-72）：读取仓库根 ``se.toml``，缺省值见 spec-infra §1.3。"""

from __future__ import annotations

import dataclasses
import ipaddress
import math
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..usage import MAX_RETENTION_DAYS


@dataclasses.dataclass(frozen=True, slots=True)
class _RunConfig:
    max_concurrency: int = 3
    attempt_limit: int = 3
    tick_interval_ms: int = 500
    shutdown_grace_s: int = 10
    retry_backoff_s: float = 0.5
    retry_backoff_max_s: float = 30.0
    heartbeat_interval_s: float = 1.0
    stall_timeout_s: float = 0.0


@dataclasses.dataclass(frozen=True, slots=True)
class _TimeoutsConfig:
    coding_s: int = 1800
    test_code_s: int = 1800
    doc_s: int = 600
    discussion_s: int = 300
    review_s: int = 600
    probe_s: int = 900


@dataclasses.dataclass(frozen=True, slots=True)
class _ModelConfig:
    request_timeout_s: int = 120
    #: Max completion tokens for one model request (e.g. long proposal revisions).
    max_tokens: int = 8192
    #: Model provider protocol (15d): ``anthropic`` or ``openai``.
    provider: str = "anthropic"
    #: Optional endpoint override; ``None`` leaves the SDK default / env.
    base_url: str | None = None
    #: Optional model id; ``None`` leaves the provider default.
    name: str | None = None
    #: Optional key env var; ``None`` leaves the provider default.
    api_key_env: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class _DiscussionConfig:
    max_rounds: int = 3


@dataclasses.dataclass(frozen=True, slots=True)
class _EvaluationConfig:
    #: Business revision budget; non-negative (0 = one evaluation round, no rewrite).
    max_revisions: int = 2
    checklist_version: str = "se-evaluation-checks-v1"
    #: Long author revisions are split into bounded output fragments at this size.
    author_revision_chunk_chars: int = 8000


@dataclasses.dataclass(frozen=True, slots=True)
class _UiConfig:
    host: str = "127.0.0.1"
    port: int = 4173
    layout_debounce_ms: int = 300
    assets_dir: str = "src/ui/dist"


@dataclasses.dataclass(frozen=True, slots=True)
class _PathsConfig:
    runs_dir: str = "runs"
    worktrees_dir: str = ".se/worktrees"
    roles_dir: str = "roles"
    skills_dir: str = "skills"


@dataclasses.dataclass(frozen=True, slots=True)
class _HarnessConfig:
    default: str = "claude"
    claude_bin: str = "claude"
    pi_bin: str = "pi"
    #: Explicit mapping from the central direct model name to the model id
    #: passed to Claude Code. When the table is present every Claude role must
    #: have an entry; an empty table falls back to ``model.name`` unchanged.
    claude_models: Mapping[str, str] = dataclasses.field(default_factory=dict)
    #: Explicit argv appended to ``harness.claude_bin`` / ``harness.pi_bin``
    #: (TOML array). Empty keeps the harness' registered headless flags.
    claude_args: tuple[str, ...] = ()
    pi_args: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class _GitConfig:
    bin: str = "git"


@dataclasses.dataclass(frozen=True, slots=True)
class _LogConfig:
    level: str = "info"


@dataclasses.dataclass(frozen=True, slots=True)
class _UsageConfig:
    """Usage-observability ledger settings (#157 / D-130, D-131)."""

    #: When false no ``usage.jsonl`` / ``usage.json`` is written; scheduling and
    #: sealing are unaffected and queries degrade to "no usage records".
    enabled: bool = True
    #: Retention window recorded in ``usage.json.retention`` and used by
    #: ``se usage prune``; ``expires_at = last recorded_at + retention_days``.
    retention_days: int = 30


@dataclasses.dataclass(frozen=True, slots=True)
class Config:
    """``se.toml`` 的只读视图；每个配置节对应一个子对象。"""

    run: _RunConfig = dataclasses.field(default_factory=_RunConfig)
    timeouts: _TimeoutsConfig = dataclasses.field(default_factory=_TimeoutsConfig)
    model: _ModelConfig = dataclasses.field(default_factory=_ModelConfig)
    discussion: _DiscussionConfig = dataclasses.field(default_factory=_DiscussionConfig)
    evaluation: _EvaluationConfig = dataclasses.field(default_factory=_EvaluationConfig)
    ui: _UiConfig = dataclasses.field(default_factory=_UiConfig)
    paths: _PathsConfig = dataclasses.field(default_factory=_PathsConfig)
    harness: _HarnessConfig = dataclasses.field(default_factory=_HarnessConfig)
    git: _GitConfig = dataclasses.field(default_factory=_GitConfig)
    log: _LogConfig = dataclasses.field(default_factory=_LogConfig)
    usage: _UsageConfig = dataclasses.field(default_factory=_UsageConfig)


_SECTIONS: dict[str, type[Any]] = {
    "run": _RunConfig,
    "timeouts": _TimeoutsConfig,
    "model": _ModelConfig,
    "discussion": _DiscussionConfig,
    "evaluation": _EvaluationConfig,
    "ui": _UiConfig,
    "paths": _PathsConfig,
    "harness": _HarnessConfig,
    "git": _GitConfig,
    "log": _LogConfig,
    "usage": _UsageConfig,
}


def _check_known_keys(data: Mapping[str, Any]) -> None:
    for section, values in data.items():
        section_type = _SECTIONS.get(section)
        if section_type is None:
            raise ValueError(f"未知配置节：{section}")
        if not isinstance(values, Mapping):
            raise ValueError(f"配置节 {section!r} 必须是表")
        known = {field.name for field in dataclasses.fields(section_type)}
        unknown = sorted(set(values) - known)
        if unknown:
            names = "、".join(f"{section}.{key}" for key in unknown)
            raise ValueError(f"未知配置键：{names}")


def _merge(
    defaults: dict[str, dict[str, Any]], loaded: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    merged = {section: dict(values) for section, values in defaults.items()}
    for section, values in loaded.items():
        merged[section].update(values)
    return merged


def _build(data: Mapping[str, dict[str, Any]]) -> Config:
    # TOML arrays arrive as lists; normalize to the frozen tuple shape so the
    # config view never hands downstream code a mutable sequence. Only a real
    # list is normalized: a scalar or inline table must reach ``_validate_value``
    # unchanged so it is rejected instead of silently becoming a char tuple /
    # dict-keys tuple that would later be spawned as argv.
    harness_data = dict(data["harness"])
    for key in ("claude_args", "pi_args"):
        if isinstance(harness_data.get(key), list):
            harness_data[key] = tuple(harness_data[key])
    config = Config(
        run=_RunConfig(**data["run"]),
        timeouts=_TimeoutsConfig(**data["timeouts"]),
        model=_ModelConfig(**data["model"]),
        discussion=_DiscussionConfig(**data["discussion"]),
        evaluation=_EvaluationConfig(**data["evaluation"]),
        ui=_UiConfig(**data["ui"]),
        paths=_PathsConfig(**data["paths"]),
        harness=_HarnessConfig(**harness_data),
        git=_GitConfig(**data["git"]),
        log=_LogConfig(**data["log"]),
        usage=_UsageConfig(**data["usage"]),
    )
    _validate_values(config)
    if config.run.retry_backoff_max_s < config.run.retry_backoff_s:
        raise ValueError("配置项 run.retry_backoff_max_s 必须不小于 run.retry_backoff_s")
    if config.run.heartbeat_interval_s <= 0:
        raise ValueError("配置项 run.heartbeat_interval_s 必须大于 0")
    if config.model.provider not in {"anthropic", "openai"}:
        raise ValueError(
            f"配置项 model.provider 必须是 anthropic 或 openai，当前为 {config.model.provider!r}"
        )
    if config.model.name is not None:
        _check_model_id("model.name", config.model.name)
    for source, target in config.harness.claude_models.items():
        _check_model_id("harness.claude_models 的键", source)
        _check_model_id(f"harness.claude_models[{source!r}]", target)
    if config.ui.port > 65535:
        raise ValueError(f"配置项 ui.port 必须在 1..65535，当前为 {config.ui.port}")
    if config.usage.retention_days > MAX_RETENTION_DAYS:
        raise ValueError(
            f"配置项 usage.retention_days 必须在 1..{MAX_RETENTION_DAYS}，"
            f"当前为 {config.usage.retention_days}"
        )
    _check_loopback_host(config.ui.host)
    return config


def _validate_values(config: Config) -> None:
    """按字段声明逐项校验配置值，把配置错误挡在启动期（G-58）。

    期望类型从各 dataclass 字段的默认值推导，不另维护键清单；新增字段会自动
    纳入校验，避免校验表与字段表漂移导致类型错误漏到下游 ``Path`` / 子进程 /
    ``logging`` 才爆出。
    """
    for section, section_type in _SECTIONS.items():
        values = getattr(config, section)
        for field in dataclasses.fields(section_type):
            template = field.default
            if template is dataclasses.MISSING:
                factory = field.default_factory
                if factory is dataclasses.MISSING:
                    raise TypeError(f"配置项 {section}.{field.name} 缺少默认值")
                template = factory()
            _validate_value(section, field.name, getattr(values, field.name), template)


#: Integer fields that allow zero (spec-evaluation §1.4/§4.4: 0 = single round).
_NON_NEGATIVE_INT_FIELDS = frozenset({("evaluation", "max_revisions")})


def _validate_value(section: str, key: str, value: Any, template: Any) -> None:
    """校验单个配置项：整数必须为正（evaluation.max_revisions 可为 0），字符串必须非空（§1.3）。"""
    name = f"{section}.{key}"
    if type(template) is int:
        if type(value) is not int:
            raise TypeError(f"配置项 {name} 必须是整数，当前为 {value!r}")
        if (section, key) in _NON_NEGATIVE_INT_FIELDS:
            if value < 0:
                raise ValueError(f"配置项 {name} 必须是非负整数，当前为 {value!r}")
        elif value <= 0:
            raise ValueError(f"配置项 {name} 必须是正整数，当前为 {value!r}")
    elif type(template) is float:
        if type(value) not in (int, float) or not math.isfinite(float(value)):
            raise TypeError(f"配置项 {name} 必须是有限数值，当前为 {value!r}")
        if value < 0:
            raise ValueError(f"配置项 {name} 必须是非负数值，当前为 {value!r}")
    elif type(template) is str:
        if type(value) is not str:
            raise TypeError(f"配置项 {name} 必须是字符串，当前为 {value!r}")
        if not value.strip():
            raise ValueError(f"配置项 {name} 不能为空字符串，当前为 {value!r}")
    elif type(template) is tuple:
        if type(value) not in (list, tuple):
            raise TypeError(f"配置项 {name} 必须是字符串数组，当前为 {value!r}")
        for item in value:
            if type(item) is not str or not item.strip():
                raise ValueError(f"配置项 {name} 的数组元素必须是非空字符串，当前为 {item!r}")
    elif type(template) is bool:
        if type(value) is not bool:
            raise TypeError(f"配置项 {name} 必须是布尔值，当前为 {value!r}")
    elif isinstance(template, Mapping):
        if not isinstance(value, Mapping):
            raise TypeError(f"配置项 {name} 必须是字符串映射，当前为 {value!r}")
        for map_key, map_value in value.items():
            if type(map_key) is not str or not map_key.strip():
                raise ValueError(f"配置项 {name} 的键必须是非空字符串，当前为 {map_key!r}")
            if type(map_value) is not str or not map_value.strip():
                raise ValueError(f"配置项 {name} 的值必须是非空字符串，当前为 {map_value!r}")
    elif template is None:
        # Optional string field: unset (None) or a non-empty string.
        if value is not None and type(value) is not str:
            raise TypeError(f"配置项 {name} 必须是字符串或未设置，当前为 {value!r}")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"配置项 {name} 不能为空字符串，当前为 {value!r}")
    else:
        raise TypeError(f"配置项 {name} 的默认值类型不受支持：{template!r}")


def _check_loopback_host(host: str) -> None:
    """``ui.host`` 只能是 loopback 地址（spec-infra §1.3 / D-084）。"""
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError(f"配置项 ui.host 必须是 loopback 地址，当前为 {host!r}") from exc
    if not address.is_loopback:
        raise ValueError(f"配置项 ui.host 必须是 loopback 地址，当前为 {host!r}")


def _check_model_id(name: str, value: str) -> None:
    """Reject identifiers that could be mistaken for flags or split as argv."""
    if (
        len(value) > 256
        or value.startswith("-")
        or any(character.isspace() or ord(character) < 32 for character in value)
    ):
        raise ValueError(f"配置项 {name} 不是合法模型标识：{value!r}")


def _resolve_cli_model(config: Config, harness: str) -> str:
    """Resolve one CLI role model from the central config (T01).

    Claude Code roles are keyed by ``[model].name`` in the explicit
    ``[harness.claude_models]`` table whenever that table is configured. An
    absent table keeps the same-id default. No built-in guessed model id is
    substituted.
    """
    source = config.model.name
    if source is None:
        raise ValueError(f"配置错误：缺少 {harness!r} 的 CLI 模型来源；请先配置 [model].name")
    if harness != "claude" or not config.harness.claude_models:
        return source
    target = config.harness.claude_models.get(source)
    if target is None:
        raise ValueError(
            f"配置错误：model.name={source!r} 在 [harness.claude_models] 中缺少 "
            "Claude Code 模型映射；拒绝猜测模型名"
        )
    return target


def _default_config_path() -> Path:
    """缺省 ``se.toml`` 位于操作员执行命令的仓库根，即当前工作目录。

    不依据 ``__file__`` 推断包安装位置：wheel 安装后没有源码树，那种推断会静默
    指向 site-packages 并回落到全默认值；改用工作目录后，安装形态不影响定位。
    """
    return Path.cwd() / "se.toml"


def load_config(path: str | Path | None = None) -> Config:
    """加载配置；``path`` 缺省为仓库根 ``se.toml``。

    ``se.toml`` 不存在时返回 §1.3 的全部默认值；文件存在时按节覆盖默认值。
    文件按 UTF-8 解码并容忍 BOM（Windows 编辑器常见），再交给 ``tomllib.loads``。
    """
    config_path = Path(path) if path is not None else _default_config_path()
    defaults = dataclasses.asdict(Config())
    if not config_path.exists():
        return _build(defaults)
    loaded = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    _check_known_keys(loaded)
    return _build(_merge(defaults, loaded))


__all__ = ["Config", "load_config"]
