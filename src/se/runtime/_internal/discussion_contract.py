"""Discussion speech contracts and role-prompt extraction (#38).

The three discussion roles (pm / architect / planner) each carry a separate
discussion-speech block in ``roles/<role>/prompt.md``. This module exposes the
strict payload schema for one speech, extracts that block from the role files,
and validates role payloads (unified ``doc`` payload or ``discussion`` speech)
without the loose ``additionalProperties: true`` in the old skeleton schemas.

Only the public symbols re-exported by ``se.runtime`` are contracts; the
helpers stay internal (D-080 / CLAUDE.md #3).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ...roles import load_roles

#: Fixed speaking order and participant set (spec-execution §4.6).
DISCUSSION_ROLES: tuple[str, ...] = ("pm", "architect", "planner")

_DISCUSSION_FIELDS = frozenset({"claim", "evidence", "risk", "response_to", "stop"})
_DISCUSSION_PROMPT_BEGIN = "<!-- se-discussion-prompt: discussion -->\n"
_DISCUSSION_PROMPT_END = "<!-- /se-discussion-prompt -->"
_NON_EMPTY = r"\S"

DISCUSSION_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claim": {"type": "string", "minLength": 1, "pattern": _NON_EMPTY},
        "evidence": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string", "minLength": 1, "pattern": _NON_EMPTY},
                    "quote": {"type": "string", "minLength": 1, "pattern": _NON_EMPTY},
                },
                "required": ["ref", "quote"],
                "additionalProperties": False,
            },
        },
        "risk": {"type": "string"},
        "response_to": {
            "oneOf": [
                {"type": "string", "minLength": 1, "pattern": _NON_EMPTY},
                {"type": "null"},
            ]
        },
        "stop": {"type": "boolean"},
    },
    "required": ["claim", "evidence", "risk", "response_to", "stop"],
    "additionalProperties": False,
}


def discussion_system_prompt(role_code: str) -> str:
    """Return the discussion-speech system prompt for a discussion role.

    The prompt lives in its own marked block, isolated from the document
    prompts (P-PROPOSAL / P-REQUIREMENT / ...). Raises ``ValueError`` for an
    unknown role or a missing block so a broken role file fails loudly.
    """
    if role_code not in DISCUSSION_ROLES:
        raise ValueError(f"不是讨论角色：{role_code!r}（可选：{', '.join(DISCUSSION_ROLES)}）")
    role = load_roles()[role_code]
    text = role.prompt.replace("\r\n", "\n").replace("\r", "\n")
    start = text.find(_DISCUSSION_PROMPT_BEGIN)
    if start < 0:
        raise ValueError(
            f"roles/{role_code}/prompt.md 缺少讨论发言提示块（{_DISCUSSION_PROMPT_BEGIN.strip()}）"
        )
    start += len(_DISCUSSION_PROMPT_BEGIN)
    stop = text.find(_DISCUSSION_PROMPT_END, start)
    if stop < 0:
        raise ValueError(f"roles/{role_code}/prompt.md 的讨论发言提示块缺少结束标记")
    block = text[start:stop].strip()
    if not block:
        raise ValueError(f"roles/{role_code}/prompt.md 的讨论发言提示块为空")
    return block


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def _validate(value: Any, schema: Mapping[str, Any], path: str) -> None:
    branches = schema.get("oneOf")
    if isinstance(branches, Sequence) and not isinstance(branches, (str, bytes)):
        matched = 0
        errors: list[str] = []
        for branch in branches:
            if not isinstance(branch, Mapping):
                continue
            try:
                _validate(value, branch, path)
            except ValueError as exc:
                errors.append(str(exc))
            else:
                matched += 1
        if matched != 1:
            detail = errors[0] if errors else "没有可用候选"
            raise ValueError(f"{path} 必须恰好匹配一个候选载荷形状（匹配 {matched} 个）：{detail}")
        return

    expected = schema.get("type")
    if isinstance(expected, str):
        if not _matches_type(value, expected):
            raise ValueError(f"{path} 的类型应为 {expected}，实际为 {type(value).__name__}")
    elif isinstance(expected, Sequence) and not isinstance(expected, (str, bytes)):
        if not any(isinstance(item, str) and _matches_type(value, item) for item in expected):
            raise ValueError(f"{path} 的类型应属于 {list(expected)}，实际为 {type(value).__name__}")

    if isinstance(value, str):
        minimum = schema.get("minLength")
        if isinstance(minimum, int) and len(value) < minimum:
            raise ValueError(f"{path} 不能为空字符串" if minimum == 1 else f"{path} 长度不足")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, value) is None:
            raise ValueError(f"{path} 不能为空白字符串")

    if isinstance(value, list):
        minimum = schema.get("minItems")
        if isinstance(minimum, int) and len(value) < minimum:
            raise ValueError(f"{path} 至少需要 {minimum} 项")
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                _validate(item, items, f"{path}[{index}]")

    if isinstance(value, Mapping):
        required = schema.get("required")
        if isinstance(required, Sequence) and not isinstance(required, (str, bytes)):
            missing = [str(key) for key in required if key not in value]
            if missing:
                raise ValueError(f"{path} 缺少必需字段：{', '.join(missing)}")
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            for key, subschema in properties.items():
                if key in value and isinstance(subschema, Mapping):
                    _validate(value[key], subschema, f"{path}.{key}")
            if schema.get("additionalProperties") is False:
                extra = sorted(str(key) for key in value if key not in properties)
                if extra:
                    raise ValueError(f"{path} 含未声明字段：{', '.join(extra)}")


def _schema_branches(schema: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    branches = schema.get("oneOf")
    if isinstance(branches, Sequence) and not isinstance(branches, (str, bytes)):
        return [branch for branch in branches if isinstance(branch, Mapping)]
    return [schema]


def _is_discussion_branch(branch: Mapping[str, Any]) -> bool:
    required = branch.get("required")
    if not isinstance(required, Sequence) or isinstance(required, (str, bytes)):
        return False
    return _DISCUSSION_FIELDS <= {str(item) for item in required}


def validate_role_payload(role_code: str, ticket_kind: str, payload: Any) -> None:
    """Validate one role payload for a ``doc`` or ``discussion`` ticket.

    Raises ``ValueError`` on the first violation; returns ``None`` when the
    payload matches the role's strict ``output.schema.json`` branch for the
    ticket kind. For ``discussion`` tickets the canonical
    :data:`DISCUSSION_OUTPUT_SCHEMA` is also enforced, so a document payload
    cannot be accepted as a speech (and vice versa).
    """
    if ticket_kind not in {"doc", "discussion"}:
        raise ValueError(f"未知票型：{ticket_kind!r}（只支持 doc / discussion）")
    roles = load_roles()
    if role_code not in roles:
        raise ValueError(f"未知角色：{role_code!r}")
    schema = roles[role_code].output_schema
    branches = _schema_branches(schema)
    if ticket_kind == "discussion":
        _validate(payload, DISCUSSION_OUTPUT_SCHEMA, "$")
        discussion_branches = [branch for branch in branches if _is_discussion_branch(branch)]
        if not discussion_branches:
            raise ValueError(f"roles/{role_code}/output.schema.json 缺少讨论发言候选载荷形状")
        for branch in discussion_branches:
            _validate(payload, branch, "$")
        return
    doc_branches = [branch for branch in branches if not _is_discussion_branch(branch)]
    if not doc_branches:
        raise ValueError(f"roles/{role_code}/output.schema.json 缺少文档候选载荷形状")
    last_error: ValueError | None = None
    for branch in doc_branches:
        try:
            _validate(payload, branch, "$")
        except ValueError as exc:
            last_error = exc
        else:
            return
    assert last_error is not None
    raise last_error


__all__ = [
    "DISCUSSION_OUTPUT_SCHEMA",
    "DISCUSSION_ROLES",
    "discussion_system_prompt",
    "validate_role_payload",
]
