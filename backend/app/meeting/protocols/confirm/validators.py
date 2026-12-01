"""确认协议 / 模型回复的结构校验，只收集问题、不做裁决。"""
from __future__ import annotations

from .constants import RESULT_NAMES, Validator


def _validate_expected(indexes: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("expected")
        if not isinstance(rows, list):
            return ["expected 须是数组"]
        if any(not isinstance(row, dict) for row in rows):
            return ["expected 的每一项须是对象"]
        if {str(row.get("index")) for row in rows} != set(indexes):
            return [f"expected 须恰好覆盖这些决策点：{indexes}"]
        return [f"{row.get('index')}：content 不能为空" for row in rows
                if not isinstance(row.get("content"), str) or not row["content"].strip()]

    return validate


def _validate_fidelity(indexes: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("checks")
        if not isinstance(rows, list):
            return ["checks 须是数组"]
        if any(not isinstance(row, dict) for row in rows):
            return ["checks 的每一项须是对象"]
        if {str(row.get("index")) for row in rows} != set(indexes):
            return [f"checks 须恰好覆盖这些决策点：{indexes}"]
        issues: list[str] = []
        for row in rows:
            result = row.get("result")
            if result not in RESULT_NAMES:
                issues.append(f"{row.get('index')}：result 须是 faithful、distorted、missing 之一")
            elif result != "faithful" and not str(row.get("reason") or "").strip():
                issues.append(f"{row.get('index')}：走样和遗漏必须写 reason")
        added = data.get("added")
        if added is not None:
            if not isinstance(added, list):
                issues.append("added 须是数组")
            else:
                for item in added:
                    if (not isinstance(item, dict)
                            or not str(item.get("requirement") or "").strip()
                            or not str(item.get("reason") or "").strip()):
                        issues.append("added 的每一项须有 requirement 与 reason")
        return issues

    return validate


def _validate_quality(data: dict) -> list[str]:
    rows = data.get("issues")
    if not isinstance(rows, list):
        return ["issues 须是数组"]
    return [f"第 {position + 1} 条意见缺少 requirement 或 problem"
            for position, row in enumerate(rows)
            if not isinstance(row, dict)
            or not str(row.get("requirement") or "").strip()
            or not str(row.get("problem") or "").strip()]


def _validate_items(*, allow_empty: bool) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("items")
        if not isinstance(rows, list):
            return ["items 须是数组"]
        if not allow_empty and not rows:
            return ["items 须是非空数组"]
        return [f"第 {position + 1} 条缺少 problem"
                for position, row in enumerate(rows)
                if not isinstance(row, dict)
                or not str(row.get("problem") or "").strip()]

    return validate


def _validate_merge() -> Validator:
    """主席归类步的输出：items 是保留的条目，duplicates 是被去掉的重复条目的清单序号。"""
    def validate(data: dict) -> list[str]:
        issues = _validate_items(allow_empty=True)(data)
        duplicates = data.get("duplicates")
        if duplicates is not None and not (
                isinstance(duplicates, list)
                and all(isinstance(row, (int, str)) for row in duplicates)):
            issues.append("duplicates 须是序号数组")
        return issues

    return validate
