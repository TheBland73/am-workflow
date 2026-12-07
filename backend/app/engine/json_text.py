"""从模型回复里抠出第一个 JSON 对象。

单步对话的调用方（裁决写要点、会议的每一轮发言、文档代理）都要从自由文本里取一段结构化的
东西，这件事与「agent 怎么干活」无关。放在这里，是为了让它们不必为了一个纯函数去 import
工具循环——`agent_loop` 是 P3-2 要删掉的对象，纯函数不该跟着陪葬。
"""

from __future__ import annotations

import json

__all__ = ["extract_json"]


def extract_json(text: str) -> dict | None:
    """取第一个 ``{`` 到最后一个 ``}`` 之间的内容并解析；不成对象就返回 None。"""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
