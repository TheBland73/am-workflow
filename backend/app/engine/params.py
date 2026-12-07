"""参数表与运行级配置。

参数表、自动化等级预设、各类确认点的判据文本都写在模板 JSON 里：
- params：按协议分组，每项含 type、default，以及 min、max、choices、title、recommend、hint
- automation_levels：自动化等级 → 各确认点的判定者
- rubrics：确认点的判据文本
运行级配置（runs.config_json）：
- automation: {"level": "L2", "checkpoints": {"consensus": "human", ...}}
- params: {"discussion": {"rounds_max": 10}, ...}
- rosters: {"participants": {...}, "reviewers": [...]}
"""
from __future__ import annotations

import math

from app.conversation.policy import policy_from_config, validate_context_policy
from app.db.base import session_scope
from app.db.models import Node, Run, Workflow
from app.engine.node_types import kinds
from app.engine.templates import workflow_definition

DEFAULT_LEVEL = "L2"

# 每个确认点允许的判定者
VALID_DECIDERS: dict[str, tuple[str, ...]] = {
    "clarify": ("human", "proxy"),
    "roster": ("human", "auto"),
    "consensus": ("human", "program", "program_fallback"),
    "proposal": ("human", "auto"),
    "review": ("human", "model", "auto"),
    "requirement": ("human", "model"),
    # 组会模板后半段（设计/任务图）的确认点：默认 auto，可按需改成 human/model
    "design_gate": ("human", "model", "auto"),
    "tasks_gate": ("human", "model", "auto"),
}

_KIND_LABEL = {"int": "整数", "float": "数字", "bool": "布尔值"}


# —— 输出 token 预算（P0-4）：模型条目可以用 max_output_tokens 覆盖默认值 ——
#: 输出上限的下界：再小就写不出完整的一节方案
MIN_OUTPUT_TOKENS = 256
#: 完全未配置时的兜底：沿用旧的 4096，老模型与老库的行为因此不变
FALLBACK_OUTPUT_TOKENS = 4096
#: 输入侧至少要留下的空间：输出上限不能把整个上下文窗口吃光
OUTPUT_INPUT_HEADROOM = 1024
#: 模型名的默认输出上限：deepseek 两个模型放开到 32768（预设里 8192 会腰斩长方案）
DEFAULT_OUTPUT_TOKENS: dict[str, int] = {
    "deepseek-chat": 32768,
    "deepseek-reasoner": 32768,
}
#: 历史默认值：预设/老库里写死的 4096、8192 不算用户显式覆盖
LEGACY_OUTPUT_TOKENS = frozenset({4096, 8192})


def output_ceiling(context_window: int) -> int:
    """输出上限的上界：上下文窗口减去给输入预留的空间，不低于 MIN_OUTPUT_TOKENS。"""
    window = int(context_window or 0)
    if window <= MIN_OUTPUT_TOKENS + OUTPUT_INPUT_HEADROOM:
        return MIN_OUTPUT_TOKENS
    return window - OUTPUT_INPUT_HEADROOM


def _output_spec(context_window: int) -> dict:
    """把输出上限塞进 _coerce 的参数表形状，越界文案与其它参数保持一致。"""
    return {"type": "int", "title": "模型的最大输出 token",
            "min": MIN_OUTPUT_TOKENS, "max": output_ceiling(context_window)}


def _as_int(value) -> int | None:
    """能当整数看就当整数看；bool 不算（True 不该被当成 1）。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def output_token_limit(model_name: str, context_window: int,
                       configured: int | None = None) -> tuple[int | None, str | None]:
    """归一化模型条目的 max_output_tokens，返回 (生效值, 中文错误文案)。

    判定顺序：
    - configured 为空或等于历史默认（4096/8192）时，deepseek 系列改用
      DEFAULT_OUTPUT_TOKENS 里的新默认 32768；其它模型仍以 configured 为准。
    - 越界不静默截断：返回 (None, 错误文案)，由调用方回落到兜底值并把错误报出去。
    """
    name = str(model_name or "").strip().lower()
    raw = _as_int(configured)
    default = DEFAULT_OUTPUT_TOKENS.get(name)
    if default is not None and (raw is None or raw in LEGACY_OUTPUT_TOKENS):
        raw = default
    if raw is None:
        return None, None
    value, error = _coerce("max_output_tokens", _output_spec(context_window), raw)
    return (value if isinstance(value, int) else None), error


def output_cap_for(model) -> tuple[int, str | None]:
    """模型（ModelInfo 或同形对象）单次请求的输出上限，返回 (上限, 错误文案)。

    完全未配置时按「旧兜底 4096 与窗口上界取小」处理，保证老模型行为不变。
    """
    name = str(getattr(model, "model_name", "") or "")
    window = int(getattr(model, "context_window", 0) or 0)
    limit, error = output_token_limit(name, window, getattr(model, "max_output_tokens", None))
    if limit is None:
        return min(FALLBACK_OUTPUT_TOKENS, output_ceiling(window)), error
    return limit, error


def _coerce(key: str, spec: dict, raw) -> tuple[object | None, str | None]:
    kind = spec.get("type", "str")
    title = spec.get("title", key)
    try:
        if kind == "int":
            if isinstance(raw, bool):
                raise ValueError
            if isinstance(raw, float) and not raw.is_integer():
                raise ValueError                       # 2.5 不能静默截断成 2
            value: object = int(raw)
        elif kind == "float":
            if isinstance(raw, bool):
                raise ValueError
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError                       # NaN / inf 不能通过范围比较
        elif kind == "bool":
            value = (str(raw).strip().lower() in ("1", "true", "yes", "on")) if isinstance(raw, str) else bool(raw)
        else:
            value = str(raw)
    except (TypeError, ValueError, OverflowError):
        return None, f"{title}须是{_KIND_LABEL.get(kind, '文本')}"
    if kind in ("int", "float"):
        if "min" in spec and value < spec["min"]:
            return None, f"{title}不能小于 {spec['min']}"
        if "max" in spec and value > spec["max"]:
            return None, f"{title}不能大于 {spec['max']}"
    if spec.get("choices") and value not in spec["choices"]:
        return None, f"{title}只能是 {'、'.join(map(str, spec['choices']))} 之一"
    return value, None


def _cross_rules(values: dict) -> list[str]:
    errors: list[str] = []
    pairs = (("participants_min", "participants_max", "参会人数"),
             ("reviewers_min", "reviewers_max", "评审者人数"))
    for low, high, title in pairs:
        if low in values and high in values and values[low] > values[high]:
            errors.append(f"{title}的下限不能大于上限")
    if "compact_at" in values or "compact_to" in values:
        # 压缩参数之间的联动规则与通用上下文模块保持同一份实现
        errors += validate_context_policy(policy_from_config(values))
    return errors


def merge_params(schema: dict, overrides: dict | None) -> tuple[dict, list[str]]:
    """返回 (生效值, 错误列表)。不在参数表里的覆盖项被忽略。"""
    schema = schema if isinstance(schema, dict) else {}
    errors: list[str] = []
    if overrides is not None and not isinstance(overrides, dict):
        errors.append("参数覆盖须是对象")
        overrides = {}
    overrides = overrides or {}
    values: dict = {}
    for key, spec in schema.items():
        value, error = _coerce(key, spec, overrides.get(key, spec.get("default")))
        if error:
            errors.append(error)
            value = spec.get("default")
        values[key] = value
    return values, errors + _cross_rules(values)


def effective_params(definition: dict, config: dict | None) -> dict[str, dict]:
    """每个参数分组的生效值：模板默认值叠加运行级配置。有错误的项回落到默认值。"""
    config = config if isinstance(config, dict) else {}
    overrides = config.get("params")
    if not isinstance(overrides, dict):
        overrides = {}
    return {section: merge_params(schema, overrides.get(section))[0]
            for section, schema in (definition.get("params") or {}).items()}


def _deciders_for(definition: dict, checkpoint: str) -> tuple[str, ...] | None:
    """某个确认点允许的判定者；不是确认点时返回 None。

    模板里的人工门节点也可以按节点键逐个配置（设计之后的门想用模型判定时这样做），
    这类确认点的判定者只能是人或模型。
    """
    if checkpoint in VALID_DECIDERS:
        return VALID_DECIDERS[checkpoint]
    if checkpoint == "gate_proposal":
        # 方案确认点在模型模式下不调用裁决模型，直接送评审（详设 §5.3）
        return ("human", "auto")
    is_gate = any(kinds.kind_for(node.get("type_key"), fallback=node.get("type")) == "HUMAN_GATE"
                  and node.get("key") == checkpoint
                  for node in definition.get("nodes") or [])
    return ("human", "model") if is_gate else None


def validate_run_config(definition: dict, config: dict | None) -> list[str]:
    config = config if isinstance(config, dict) else {}
    errors: list[str] = []
    automation = config.get("automation")
    if automation is not None and not isinstance(automation, dict):
        errors.append("自动化配置须是对象")
        automation = {}
    automation = automation or {}
    checkpoints = automation.get("checkpoints")
    if checkpoints is not None and not isinstance(checkpoints, dict):
        errors.append("自动化确认点覆盖须是对象")
        checkpoints = {}
    level = str(automation.get("level") or DEFAULT_LEVEL)
    if level not in (definition.get("automation_levels") or {}):
        errors.append(f"未知的自动化等级：{level}")
    for checkpoint, decider in (checkpoints or {}).items():
        allowed = _deciders_for(definition, checkpoint)
        if allowed is None:
            errors.append(f"未知的确认点：{checkpoint}")
        elif decider not in allowed:
            errors.append(f"确认点 {checkpoint} 的判定者只能是 {allowed} 之一")
    params = definition.get("params") or {}
    raw_params = config.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        errors.append("参数配置须是对象")
        raw_params = {}
    for section, values in (raw_params or {}).items():
        if section not in params:
            errors.append(f"未知的参数分组：{section}")
            continue
        if not isinstance(values, dict):
            errors.append(f"参数分组 {section} 须是对象")
            continue
        errors += merge_params(params[section], values)[1]
    rosters = config.get("rosters")
    if rosters is not None and not isinstance(rosters, dict):
        errors.append("名单配置须是对象")
        rosters = None
    return errors + validate_rosters(rosters)


def _resolve_decider(definition: dict | None, run_config: dict | None, checkpoint: str,
                     default: str) -> tuple[str, str]:
    """判定者与它的来源，返回 (判定者, "override" | "preset" | "default")。

    解析顺序：逐确认点覆盖 > 自动化等级预设 > 默认值。形状不合法的那一层直接跳过
    （配置形状由 validate_run_config 负责报错，这里不做二次崩溃）。
    """
    automation = (run_config or {}).get("automation")
    automation = automation if isinstance(automation, dict) else {}
    overrides = automation.get("checkpoints")
    override = overrides.get(checkpoint) if isinstance(overrides, dict) else None
    if override:
        return str(override), "override"
    levels = (definition or {}).get("automation_levels")
    levels = levels if isinstance(levels, dict) else {}
    preset = levels.get(str(automation.get("level") or DEFAULT_LEVEL))
    preset = preset if isinstance(preset, dict) else {}
    value = preset.get(checkpoint)
    if value:
        return str(value), "preset"
    return str(default), "default"


def decider_for(run_config: dict | None, definition: dict | None, checkpoint: str,
                default: str = "human") -> str:
    """逐确认点覆盖 > 自动化等级预设 > 默认值。"""
    return _resolve_decider(definition, run_config, checkpoint, default)[0]


def decider_source(definition: dict | None, config: dict | None, checkpoint: str,
                   default: str = "human") -> str:
    """某个确认点的判定者来自哪一层：override（显式覆盖）/ preset（等级预设）/ default（兜底）。

    与 ``decider_for`` 共用同一条解析链；``default`` 只参与取值、不影响来源判定 ——
    预设里恰好写成同一个值也算 preset，调用方才能区分「配置生效」与「碰巧一样」。
    """
    return _resolve_decider(definition, config, checkpoint, default)[1]


def apply_run_config(run_id: str, definition: dict, config: dict | None,
                     *, only_pending: bool = False) -> list[str]:
    """把生效参数写进会议节点的 config.params；复审与需求复核的轮次上限写进 max_rounds。

    only_pending 为真时只处理还没开始执行的会议节点。返回参数校验的错误列表。
    """
    params = effective_params(definition, config)
    errors = [error for section in params for error in merge_params(
        (definition.get("params") or {}).get(section, {}),
        ((config or {}).get("params") or {}).get(section))[1]]
    with session_scope() as s:
        for node in s.query(Node).filter(Node.run_id == run_id, Node.type == "MEETING").all():
            if only_pending and node.status not in ("pending", "ready"):
                continue
            protocol = (node.config_json or {}).get("protocol")
            if not isinstance(protocol, str) or protocol not in params:
                continue
            config_json = dict(node.config_json or {})
            config_json["params"] = params[protocol]
            if protocol in ("review", "confirm") and "rounds_max" in params[protocol]:
                config_json["max_rounds"] = params[protocol]["rounds_max"]
            node.config_json = config_json
    return errors


def run_of(run_id: str) -> dict:
    """取运行的模板键与运行级配置。"""
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            return {"template_key": "", "config": {}}
        workflow = s.get(Workflow, run.workflow_id)
        return {"template_key": workflow.template_key if workflow else "",
                "config": dict(run.config_json or {})}


def definition_of(run_id: str) -> dict:
    """运行的模板定义：自动化等级预设与判据文本从这里读。"""
    template_key = run_of(run_id)["template_key"]
    return workflow_definition(template_key) if template_key else {}


_ROSTER_GROUPS = ("participants", "reviewers")


def validate_rosters(rosters: dict | None) -> list[str]:
    """名单配置的结构检查：每一组要么点名具体角色，要么给固定人数，要么不写。"""
    if rosters is None:
        return []
    if not isinstance(rosters, dict):
        return ["名单配置须是对象"]
    errors: list[str] = []
    for group, item in rosters.items():
        if group not in _ROSTER_GROUPS:
            errors.append(f"未知的名单分组：{group}")
            continue
        if not isinstance(item, dict):
            label = "参会者" if group == "participants" else "评审者"
            errors.append(f"{label}的配置须是对象")
            continue
        label = "参会者" if group == "participants" else "评审者"
        keys, count = item.get("role_keys"), item.get("count")
        if keys is not None and count is not None:
            errors.append(f"{label}只能指定具体角色或固定人数之一")
        if keys is not None and not (isinstance(keys, list) and keys
                                     and all(isinstance(key, str) and key for key in keys)):
            errors.append(f"{label}的具体角色须是非空的字符串数组")
        elif isinstance(keys, list) and len(keys) > 99:
            errors.append(f"{label}的具体角色不能超过 99 个")
        elif isinstance(keys, list) and len(set(keys)) != len(keys):
            errors.append(f"{label}的具体角色不能重复")
        if count is not None and (isinstance(count, bool) or not isinstance(count, int)
                                  or not 1 <= count <= 99):
            errors.append(f"{label}的固定人数须是 1 到 99 的整数")
    return errors
