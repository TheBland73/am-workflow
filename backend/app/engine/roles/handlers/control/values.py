"""取值、判真、比较与 JSON 兜底。"""

from __future__ import annotations

import json
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext

_MISSING = object()

_FALSE_WORDS = frozenset({"", "0", "false", "no", "off", "none", "null"})

_TERMINAL = ("done", "skipped")

_MERGE_LIMIT = 4000

class _SafeDict(dict):
    """format_map 的容错字典：模板里出现未知占位符时原样保留，不让格式化炸掉。"""

    def __missing__(self, key: str) -> str:  # type: ignore[override]
        return "{" + str(key) + "}"

def _truthy(value: Any) -> bool:
    """布尔化：与 dispatch 的 ``_truthy`` 保持同一套假值。"""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    if isinstance(value, str):
        return value.strip().lower() not in _FALSE_WORDS
    return bool(value)

def _as_int(value: Any, default: int = 0) -> int:
    """宽松取整：容忍 "3" / 3.0 / True；取不到就用默认值。"""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return default
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default

def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None

def _text(value: Any) -> str:
    """把任意值渲染成可读文本（dict/list 用 JSON，避免 repr 里出现单引号）。"""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list, tuple, set)):
        try:
            return json.dumps(support.json_safe(value), ensure_ascii=False)
        except (TypeError, ValueError):
            return str(value)
    if value is None or value is _MISSING:
        return ""
    return str(value)

def _safe_json(value: Any) -> Any:
    """证据里只放可序列化的东西；缺失哨兵转 None。"""
    if value is _MISSING:
        return None
    try:
        return support.json_safe(value)
    except (TypeError, ValueError):
        return str(value)

def _dig(data: Any, path: str) -> Any:
    """按点号路径取值：``a.b.0.c``。取不到返回 ``_MISSING``。"""
    current = data
    for part in str(path or "").split("."):
        if not part:
            continue
        if isinstance(current, dict):
            if part not in current:
                return _MISSING
            current = current[part]
            continue
        if isinstance(current, (list, tuple)):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return _MISSING
            continue
        if current is None:
            return _MISSING
        current = getattr(current, part, _MISSING)
        if current is _MISSING:
            return _MISSING
    return current

def _input_view(rc: RoleContext) -> dict:
    """route/loop 的取值视图：``source`` 指定的那份数据优先。

    取数顺序：
    1. ``cfg("source")`` 本身是 dict → 直接用；
    2. ``rc.extra["input"]`` 是 dict → 若 source 是它的键且值是 dict，取内层；
    3. ``rc.extra[source]`` 是 dict → 用它；
    4. 退回 ``rc.extra["input"]``，再不济退回节点配置本身。
    """
    source = rc.cfg("source")
    extra = rc.extra or {}
    raw_input = extra.get("input")

    def _with_alias(view: dict, original: dict) -> dict:
        # 同时保留 ``input`` 别名：配置里写 ``field: input.status`` 与 ``field: status``
        # 都能取到同一份数据，少一类“路径前缀写错就永远不命中”的坑。
        view.setdefault("input", dict(original))
        return view

    if isinstance(source, dict):
        return _with_alias(dict(source), dict(source))
    if isinstance(source, str) and source:
        if isinstance(raw_input, dict) and isinstance(raw_input.get(source), dict):
            return _with_alias(dict(raw_input[source]), dict(raw_input))
        if isinstance(extra.get(source), dict):
            return _with_alias(dict(extra[source]), dict(extra[source]))
    if isinstance(raw_input, dict):
        return _with_alias(dict(raw_input), dict(raw_input))
    return dict(rc.config)

def _compare(observed: Any, op: str, expected: Any) -> bool:
    """一条判定规则的求值。op 取值与 dispatch 的 condition 一致。"""
    name = str(op or "truthy").strip().lower()

    if name == "exists":
        return observed is not _MISSING and observed is not None
    if name == "empty":
        if observed is _MISSING or observed is None:
            return True
        if isinstance(observed, (str, list, tuple, dict, set)):
            return len(observed) == 0
        return not _truthy(observed)
    if observed is _MISSING:
        # 缺字段时除 exists/empty 外一律算“没命中”，不静默通过。
        return False

    if name == "truthy":
        return _truthy(observed)
    if name == "eq":
        return _equal(observed, expected)
    if name == "ne":
        return not _equal(observed, expected)
    if name == "in":
        if isinstance(expected, str):
            return str(observed) in expected
        if isinstance(expected, dict):
            return _text(observed) in {str(k) for k in expected.keys()}
        if isinstance(expected, (list, tuple, set)):
            return any(_equal(observed, item) for item in expected)
        return False
    if name == "contains":
        if isinstance(observed, str):
            return _text(expected) in observed
        if isinstance(observed, dict):
            return _text(expected) in {str(k) for k in observed.keys()}
        if isinstance(observed, (list, tuple, set)):
            return any(_equal(item, expected) for item in observed)
        return False
    if name in ("gt", "lt"):
        left, right = _as_float(observed), _as_float(expected)
        if left is None or right is None:
            # 数字拿不到就退化成字符串比较，保持“可判定”而不是直接失败。
            left_s, right_s = _text(observed), _text(expected)
            return left_s > right_s if name == "gt" else left_s < right_s
        return left > right if name == "gt" else left < right
    return False

def _equal(left: Any, right: Any) -> bool:
    """等值比较：先按原类型比，再按去掉空白的文本比（"1" 与 1 视为相同）。"""
    if left is _MISSING or right is _MISSING:
        return False
    try:
        if left == right:
            return True
    except (TypeError, ValueError):
        pass
    return _text(left).strip() == _text(right).strip()

def _truncate(text: str, limit: int = _MERGE_LIMIT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True
