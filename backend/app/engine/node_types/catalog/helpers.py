"""类型目录的只读工具：规范化、取字段、算指纹。"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _list(value: Any) -> list[dict[str, Any]]:
    """只保留 dict 元素；非列表一律当空 —— 指纹计算必须容错。"""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

def canonical(data: Any) -> str:
    """稳定序列化：键排序 + 紧凑分隔符 + 保留中文。"""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def type_fields(item: dict[str, Any]) -> dict[str, Any]:
    """参与内置指纹的字段（用户可改这些；builtin_key/hash 本身不算）。

    全部走 .get：调用方有时只给部分字段（例如测试里只给 name/kind），
    缺省值必须与 validate() 归一化后的结果一致，否则指纹会抖动。
    """
    return {
        "name": str(item.get("name") or ""),
        "kind": str(item.get("kind") or "exec"),
        "executor_key": str(item.get("executor_key") or ""),
        "description": str(item.get("description") or ""),
        "inputs": _list(item.get("inputs")),
        "outputs": _list(item.get("outputs")),
        "config": _list(item.get("config")),
        "ui": item.get("ui") if isinstance(item.get("ui"), dict) else {},
    }

def type_fingerprint(item: dict[str, Any]) -> str:
    payload = canonical(type_fields(item)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
