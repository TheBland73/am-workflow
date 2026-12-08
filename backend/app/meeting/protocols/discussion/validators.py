"""结构化输出的校验与归一：模型说了什么，先捏成形再判断。"""
from __future__ import annotations

import json

from app.meeting.rules import (
    LEVEL_NAMES,
)

from .constants import Validator


def _need(ok: bool, message: str) -> list[str]:
    return [] if ok else [message]


def _validate_brief(data: dict) -> list[str]:
    issues = _need(isinstance(data.get("brief"), str) and bool(data["brief"].strip()),
                   "brief 须是非空的文本")
    questions = data.get("questions", [])
    if not isinstance(questions, list) or not all(isinstance(item, str) for item in questions):
        issues.append("questions 须是字符串数组；没有要澄清的就给空数组")
    return issues


def _validate_answers(count: int) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("answers")
        if not isinstance(rows, list) or len(rows) != count:
            return [f"answers 须恰好包含 {count} 项，逐条对应问题"]
        return [f"第 {position + 1} 条回答缺少 text"
                for position, row in enumerate(rows)
                if not isinstance(row, dict) or not str(row.get("text") or "").strip()]
    return validate


def _validate_roster(library: dict, low: int, high: int) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("participants")
        if not isinstance(rows, list) or not rows:
            return ["participants 须是非空数组"]
        issues: list[str] = []
        keys = [str(row.get("role_key") or "") for row in rows if isinstance(row, dict)]
        keys = [key for key in keys if key]
        if len(set(keys)) != len(keys):
            issues.append("participants 里的 role_key 不能重复")
        for row in rows:
            if not isinstance(row, dict):
                issues.append("participants 的每一项须是对象")
                continue
            key = str(row.get("role_key") or "")
            if key and key not in library:
                issues.append(f"role_key 不存在：{key}")
            if not key and not (str(row.get("display_name") or "").strip()
                                and str(row.get("persona") or "").strip()):
                issues.append("临时角色必须同时给出 display_name 与 persona")
        if low == high:
            issues += _need(len(rows) == low, f"用户指定了固定人数：必须正好 {low} 名")
        else:
            issues += _need(low <= len(rows) <= high, f"人数须在 {low} 到 {high} 名之间")
        return issues
    return validate


def _validate_position(data: dict) -> list[str]:
    issues = []
    for key in ("must", "risks"):
        if not isinstance(data.get(key), list) or not all(isinstance(x, str) for x in data[key]):
            issues.append(f"{key} 须是字符串数组")
    issues += _need(isinstance(data.get("route"), str) and bool(data["route"].strip()),
                    "route 须是非空的文本")
    return issues


def _validate_agenda(data: dict) -> list[str]:
    rows = data.get("points")
    if not isinstance(rows, list) or not rows:
        return ["points 须是非空数组：至少提炼出一个决策点"]
    issues: list[str] = []
    if len(rows) > 10:
        # 议题膨胀会让每一轮的交锋与表态线性变长，方案迟迟收不住；
        # 超过 10 个基本可以确定是把"实现细节"也列成了决策点。
        issues.append(f"决策点过多（{len(rows)} 个）：只保留影响实现的 3–6 个，最多 10 个")
    for row in rows:
        if not isinstance(row, dict):
            issues.append("points 的每一项须是对象")
            continue
        if not isinstance(row.get("title"), str) or not row["title"].strip():
            issues.append("每个决策点须有 title")
        if row.get("question") is not None and not isinstance(row["question"], str):
            issues.append(f"{row.get('title') or '决策点'}：question 须是文本")
        options = row.get("options")
        if options is not None and (not isinstance(options, list)
                                    or not all(isinstance(item, str) for item in options)):
            issues.append(f"{row.get('title') or '决策点'}：options 须是字符串数组")
    return issues


_INDEX_ALIASES = ("index", "point", "point_id", "id", "key", "decision_point", "决策点", "编号")

_LEVEL_ALIASES = ("level", "stance_level", "立场等级", "stance", "attitude", "position", "立场", "态度", "表态")

# 等级归不出来时，用这些字段的文字兜底（"反对：范围太大" 这种）
_LEVEL_TEXT_FIELDS = ("stance", "attitude", "position", "reason", "choice")

_LEVEL_WORDS = {
    "1": 1, "同意": 1, "支持": 1, "赞成": 1, "agree": 1, "support": 1,
    "2": 2, "有保留": 2, "保留": 2, "有保留支持": 2, "reserve": 2, "concern": 2,
    "3": 3, "弃权": 3, "中立": 3, "abstain": 3,
    "4": 4, "需要更多信息": 4, "需要信息": 4, "缺信息": 4, "need_info": 4, "need info": 4,
    "5": 5, "反对": 5, "object": 5, "oppose": 5,
}


def _coerce_level(value) -> int | None:
    """把模型写的等级归一成 1..5 的整数；归不了就返回 None（交给校验器报错）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 5 else None
    if isinstance(value, float) and value.is_integer():
        number = int(value)
        return number if 1 <= number <= 5 else None
    if isinstance(value, str):
        text = value.strip().lower()
        if text.isdigit():
            number = int(text)
            return number if 1 <= number <= 5 else None
        word = _LEVEL_WORDS.get(text) or _LEVEL_WORDS.get(text.replace(" ", "_"))
        if word is not None:
            return word
        # "同意（有保留）""反对：替代方案见 D3" 这类带后缀的写法：按最长前缀认
        for key in sorted(_LEVEL_WORDS, key=len, reverse=True):
            if text.startswith(key):
                return _LEVEL_WORDS[key]
    return None


def _normalize_stances(data: dict, required: list[str] | None = None) -> None:
    """把模型常见的写法偏差归一，再交给严格校验。

    实测里模型会把 stances 写成「编号 → 表态」的字典、把 index 写成 point/id、
    把 level 写成 "支持"/"反对"/1.0 这类形式。这些都不改变语义，先在原地归一；
    归一不掉的才判失败。

    ``required`` 是这一轮必须表态的决策点。少写 ``index`` 的行会按顺序对齐回去——
    条数与待表态数量一致时，「第几条」本身就是模型表达的对应关系，不该因此整轮重来。
    """
    rows = data.get("stances")
    if rows is None:
        # 真机上模型会把外层键写成 decisions / statements / points / responses。
        # 这些只是名字不同，把内容搬到 stances 后照常归一，不整轮打回。
        for alias in ("decisions", "statements", "points", "responses", "rows"):
            value = data.get(alias)
            if isinstance(value, (list, dict, str)):
                rows = value
                data["stances"] = rows
                break
    if isinstance(rows, str):
        # 有的模型把数组又 JSON 编码成字符串塞进来
        try:
            rows = json.loads(rows)
        except (ValueError, TypeError):
            rows = None
        data["stances"] = rows
    if isinstance(rows, dict):
        values = list(rows.values())
        if values and all(isinstance(value, dict) for value in values):
            # 「编号 → 表态」的字典：把键补成 index
            rows = [{**value, "index": key} for key, value in rows.items()]
        elif any(key in rows for key in ("items", "rows", "list", "stances")):
            # 模型多包了一层 {"stances": {"items": [...]}}
            inner = next(rows[key] for key in ("items", "rows", "list", "stances") if key in rows)
            rows = inner if isinstance(inner, list) else list(values)
        elif any(key in rows for key in ("level", "reason", "choice", "stance")):
            # 只有一条表态时模型会直接给对象而不是数组
            rows = [dict(rows)]
        else:
            rows = list(values)
        data["stances"] = rows
    if not isinstance(rows, list):
        return
    if len(rows) == 1 and isinstance(rows[0], list):
        rows = rows[0]
        data["stances"] = rows
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not str(row.get("index") or "").strip():
            for alias in _INDEX_ALIASES[1:]:
                value = row.get(alias)
                if isinstance(value, (str, int)) and str(value).strip():
                    row["index"] = str(value).strip()
                    break
        for alias in _LEVEL_ALIASES:
            level = _coerce_level(row.get(alias))
            if level is not None:
                row["level"] = level
                break
        if _coerce_level(row.get("level")) is None:
            # 模型常常只写一句「反对：…」而不给等级数字，按文字判一次
            for field in _LEVEL_TEXT_FIELDS:
                level = _coerce_level(row.get(field))
                if level is not None:
                    row["level"] = level
                    break
    _align_missing_indexes(rows, required)


def _align_missing_indexes(rows: list, required: list[str] | None) -> None:
    """少写 index 的行按顺序对齐到还没被覆盖的决策点。"""
    required_indexes = [str(item).strip() for item in (required or []) if str(item).strip()]
    if not required_indexes:
        return
    objects = [row for row in rows if isinstance(row, dict)]
    covered = {str(row.get("index") or "").strip() for row in objects}
    open_indexes = [item for item in required_indexes if item not in covered]
    blank = [row for row in objects if not str(row.get("index") or "").strip()]
    if not blank or len(blank) != len(open_indexes):
        return
    for row, index in zip(blank, open_indexes, strict=False):
        row["index"] = index


def _validate_stances(required: list[str] | None = None) -> Validator:
    """表态的校验。required 给出时要求覆盖这些未了结决策点（复议后尤其重要）。"""
    required_indexes = list(required or [])

    def validate(data: dict) -> list[str]:
        _normalize_stances(data, required_indexes)
        rows = data.get("stances")
        if not isinstance(rows, list):
            return ["stances 须是数组"]
        if required_indexes and not rows:
            return ["stances 须是非空数组"]
        issues: list[str] = []
        required_fields = {2: "顾虑", 3: "弃权的原因", 4: "缺什么信息", 5: "反对的理由和替代建议"}
        covered: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                issues.append("stances 的每一项须是对象")
                continue
            index = str(row.get("index") or "").strip()
            if not index:
                issues.append("stances 的每一项须有 index")
                continue
            covered.add(index)
            level = row.get("level")
            if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 5:
                issues.append(f"{index}：level 须是 1 到 5 的整数")
            elif level >= 2 and not str(row.get("reason") or "").strip():
                issues.append(f"{index}：{LEVEL_NAMES[level]}必须写明{required_fields[level]}")
        missing = [index for index in required_indexes if index not in covered]
        if missing:
            issues.append("缺少这些未了结决策点的表态：" + "、".join(missing))
        for extra in data.get("new_points") or []:
            if not isinstance(extra, dict):
                issues.append("new_points 的每一项须是对象")
                continue
            if not isinstance(extra.get("title"), str) or not extra["title"].strip():
                issues.append("new_points 的每一项须有 title")
            level = extra.get("level")
            if level is not None and (isinstance(level, bool) or not isinstance(level, int)
                                      or not 1 <= level <= 5):
                issues.append("new_points 的 level 须是 1 到 5 的整数")
            options = extra.get("options")
            if options is not None and (not isinstance(options, list)
                                        or not all(isinstance(item, str) for item in options)):
                issues.append("new_points 的 options 须是字符串数组")
        return issues

    return validate


def _validate_summaries(open_indexes: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("summaries")
        if not isinstance(rows, list):
            return [f"summaries 须恰好覆盖这些决策点：{open_indexes}"]
        if any(not isinstance(row, dict) for row in rows):
            return ["summaries 的每一项须是对象"]
        covered = {str(row.get("index")) for row in rows}
        if covered != set(open_indexes):
            return [f"summaries 须恰好覆盖这些决策点：{open_indexes}"]
        return [f"{row['index']} 的 summary 不能为空" for row in rows
                if not isinstance(row.get("summary"), str) or not row["summary"].strip()]
    return validate


def _validate_rulings(open_indexes: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("rulings")
        if not isinstance(rows, list):
            return [f"rulings 须恰好覆盖这些决策点：{open_indexes}"]
        if any(not isinstance(row, dict) for row in rows):
            return ["rulings 的每一项须是对象"]
        covered = {str(row.get("index")) for row in rows}
        if covered != set(open_indexes):
            return [f"rulings 须恰好覆盖这些决策点：{open_indexes}"]
        issues: list[str] = []
        for row in rows:
            for field in ("conclusion", "rationale"):
                if not isinstance(row.get(field), str) or not row[field].strip():
                    issues.append(f"{row['index']} 的 {field} 不能为空")
        return issues
    return validate


def _validate_check(data: dict) -> list[str]:
    if not isinstance(data.get("ok"), bool):
        return ["ok 须是 true 或 false"]
    if data["ok"]:
        return []
    rows = data.get("issues")
    if not isinstance(rows, list) or not rows:
        return ["ok 为 false 时 issues 须列出至少一条意见"]
    return ["每条复核意见须有 problem" for row in rows
            if not isinstance(row, dict)
            or not isinstance(row.get("problem"), str) or not row["problem"].strip()]


def _validate_reopen(data: dict) -> list[str]:
    rows = data.get("points")
    if rows is None:
        return ["points 须是数组（没有需要重开的决策点时给空数组）"]
    if not isinstance(rows, list):
        return ["points 须是数组"]
    # 空数组是合法结果：反馈对不上任何决策点、或模型判断没有要重开的点。
    # 早先这里要求「至少重开或新建一个」，真实模型写回空数组就三次重试全部打回并开人工门，
    # 讨论整场被卡住；现在把空数组当作「没有再要重开的东西」交给协议按现状收尾。
    issues: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            issues.append("points 的每一项须是对象")
            continue
        index = row.get("index")
        title = row.get("title")
        if index is not None and not isinstance(index, str):
            issues.append("index 须是文本")
        if title is not None and not isinstance(title, str):
            issues.append("title 须是文本")
        if not (str(index or "").strip() or str(title or "").strip()):
            issues.append("已有的决策点给 index；新的决策点给 title")
        options = row.get("options")
        if options is not None and (not isinstance(options, list)
                                    or not all(isinstance(item, str) for item in options)):
            issues.append("options 须是字符串数组")
    return issues
