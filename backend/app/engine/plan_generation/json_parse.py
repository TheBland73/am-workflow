"""模型输出的 JSON 提取与截断抢救：从 plan_generation 拆出的叶子模块。"""
from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("am-workflow.plan")


def _balanced_objects(text: str) -> list[str]:
    """扫出文本里所有「花括号配平」的顶层 JSON 对象片段。

    不能用 `find("{")` / `rfind("}")`：模型常在正文里写「以下是任务清单 {共 30 条}」，
    或先给一段示例再给正式结果，那样首尾各取一个位置必然切错。这里按引号与转义状态机
    配平，遇到第一个能整体解析的对象就够用了。
    """
    chunks: list[str] = []
    depth = 0
    in_string = False
    escaped = False
    start = -1
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            if depth:
                depth -= 1
                if depth == 0 and start >= 0:
                    chunks.append(text[start:index + 1])
                    start = -1
    return chunks


def _has_tasks(data: object) -> bool:
    return isinstance(data, dict) and isinstance(data.get("tasks"), list)


def _extract_json(text: str) -> dict:
    """从模型输出里取出 {"tasks": [...]}。

    容忍这三种常见形态，而不是假定「整段就是一个 JSON」：整体就是 JSON；被 Markdown
    围栏包着；前后夹着说明文字、甚至夹着别的花括号片段。全都试不出来才报错，并且把
    「根本没有 JSON 对象」和「有 JSON 但没有 tasks」区分开——这两种错误的修法完全不同。
    """
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("输出中没有 JSON 对象")
    whole = re.sub(r"^```(?:json)?\s*", "", cleaned)
    whole = re.sub(r"\s*```$", "", whole).strip()
    try:
        data = json.loads(whole)
        if _has_tasks(data):
            return data
    except json.JSONDecodeError:
        pass
    saw_object = False
    for chunk in _balanced_objects(cleaned):
        try:
            data = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        saw_object = True
        if _has_tasks(data):
            return data
    if saw_object:
        raise ValueError("JSON 缺少 tasks 数组")
    raise ValueError("输出中没有 JSON 对象")


def _salvage_tasks(text: str) -> list[dict]:
    """从被截断的 JSON 里抢出已经写完的任务对象。

    推理模型的输出被 max_tokens 截断时，最后一条任务往往是半截。整份丢弃等于让一次
    十几秒的调用白跑；按顶层对象逐个解析可以把完整的那些留下，缺的交给人工补。
    续写后文本里可能出现两份同 uid 的任务（模型重头又写了一遍），保留先出现的那份。
    """
    anchor = text.find('"tasks"')
    if anchor < 0:
        return []
    start = text.find("[", anchor)
    if start < 0:
        return []
    depth = 0
    in_string = False
    escaped = False
    obj_start = -1
    items: list[dict] = []
    seen: set[str] = set()
    for index in range(start + 1, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                obj_start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and obj_start >= 0:
                chunk = text[obj_start:index + 1]
                obj_start = -1
                try:
                    parsed = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict) and parsed.get("uid"):
                    uid = str(parsed["uid"])
                    if uid in seen:
                        continue
                    seen.add(uid)
                    items.append(parsed)
        elif char == "]" and depth == 0:
            break
    return items
