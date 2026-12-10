"""junit XML 三态解析：passed / failed / skipped（S13 · 02 C5）。

只做一件事：把 pytest 写出的 junit 文件转成可判定的计数与用例状态表。
解析失败不抛异常——调用方按 ``ok=False`` 走 ``not_run``，不让格式问题伪装成通过。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"


def _case_id(classname: str, name: str) -> str:
    """``tests.test_api`` + ``test_x`` → ``tests/test_api.py::test_x``。"""
    parts = [part for part in str(classname or "").split(".") if part]
    if not parts:
        return str(name or "")
    last = parts[-1]
    if last[:1].isupper():
        # unittest 风格：classname 的最后一段是测试类
        path = "/".join(parts[:-1]) + ".py" if len(parts) > 1 else f"{last}.py"
        return f"{path}::{last}::{name}"
    return f"{'/'.join(parts)}.py::{name}"


def parse_junit(path: Path | str) -> dict:
    """返回 ``{ok, collected, passed, failed, skipped, cases}``；文件缺失/坏格式 → ok=False。"""
    target = Path(path)
    empty = {"ok": False, "collected": 0, "passed": 0, "failed": 0,
             "skipped": 0, "cases": {}}
    if not target.is_file():
        return empty
    try:
        root = ET.parse(target).getroot()
    except (ET.ParseError, OSError):
        return empty

    cases: dict[str, str] = {}
    counts = {PASSED: 0, FAILED: 0, SKIPPED: 0}
    for node in root.iter("testcase"):
        classname = str(node.get("classname") or "")
        name = str(node.get("name") or "")
        status = PASSED
        for child in node:
            tag = child.tag.lower()
            if tag in ("failure", "error"):
                status = FAILED
                break
            if tag == "skipped":
                status = SKIPPED
                break
        cases[_case_id(classname, name)] = status
        counts[status] += 1

    declared = root.get("tests")
    collected = int(declared) if declared and declared.isdigit() else len(cases)
    return {"ok": True, "collected": collected, "passed": counts[PASSED],
            "failed": counts[FAILED], "skipped": counts[SKIPPED], "cases": cases}


def status_of(junit: dict, node_id: str) -> str | None:
    """按精确用例名取三态；带参数化的用例退回同名匹配。找不到返回 None（not_run）。"""
    cases = junit.get("cases") or {}
    if node_id in cases:
        return cases[node_id]
    file_part, _, test_name = str(node_id).partition("::")
    stem = Path(file_part).stem
    head = test_name.split("[", 1)[0]
    for case_id, status in cases.items():
        if case_id.split("::")[-1].split("[", 1)[0] == head and stem in case_id:
            return status
    return None
