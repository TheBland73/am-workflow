"""从任务表反查用例、角色与序号。"""

from __future__ import annotations

import json

from .issue_normalize import (
    _text,
)


def _task_cases(task: dict) -> list[str]:
    """任务声明的验收/测试用例条目，统一成字符串列表（兼容 dict 形态）。"""
    raw = task.get("test_cases_json") or task.get("test_cases") or []
    if isinstance(raw, str):
        raw = [raw]
    cases: list[str] = []
    for item in raw or []:
        if isinstance(item, dict):
            cases.append(_text(item.get("id") or item.get("case") or json.dumps(item, ensure_ascii=False), 400))
        else:
            cases.append(_text(item, 400))
    return [case for case in cases if case]

def _task_role(task: dict) -> str:
    """任务归属角色：优先 assignee_json.role_key，其次列上的 role_key，最后兜底 dev。"""
    assignee = task.get("assignee_json") or {}
    if isinstance(assignee, str):
        try:
            assignee = json.loads(assignee)
        except (TypeError, ValueError):
            assignee = {}
    if isinstance(assignee, dict) and assignee.get("role_key"):
        return str(assignee["role_key"])
    return str(task.get("role_key") or "dev")

def _task_index(tasks: list[dict]) -> dict[str, dict]:
    """任务号索引：统一大写，避免 ``t1`` 与 ``T1`` 在返工归属上对不上。"""
    return {str(task.get("task_uid")).upper(): task for task in tasks if task.get("task_uid")}
