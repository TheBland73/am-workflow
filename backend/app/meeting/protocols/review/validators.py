"""validators：从 review.py 切出的validators。"""



from .constants import Validator


# ---------------- 校验模型的结构化输出 ----------------
def _has_problem_rows(data: dict, *, allow_empty: bool) -> list[str]:
    rows = data.get("issues")
    if not isinstance(rows, list):
        return ["issues 须是数组"]
    issues = [] if allow_empty or rows else ["issues 须是非空数组"]
    for row in rows:
        if not isinstance(row, dict):
            issues.append("每条意见须是对象")
        elif not isinstance(row.get("problem"), str) or not row["problem"].strip():
            issues.append("每条意见须有 problem")
    return issues


def _validate_intake(data: dict) -> list[str]:
    return _has_problem_rows(data, allow_empty=False)


def _validate_checklist(data: dict) -> list[str]:
    rows = data.get("checklist")
    if not isinstance(rows, list) or not rows or not all(isinstance(x, str) and x.strip()
                                                         for x in rows):
        return ["checklist 须是非空字符串数组"]
    return []


def _validate_focus(data: dict) -> list[str]:
    rows = data.get("focus")
    if not isinstance(rows, list) or not rows or not all(isinstance(x, str) and x.strip()
                                                         for x in rows):
        return ["focus 须是非空字符串数组"]
    return []


def _validate_review(data: dict, *, delta: bool = False) -> list[str]:
    strengths = data.get("strengths")
    issues = [] if isinstance(strengths, list) and all(isinstance(x, str) for x in strengths) \
        else ["strengths 须是字符串数组"]
    issues += _has_problem_rows(data, allow_empty=True)
    if delta:
        rows = data.get("resolved")
        if not isinstance(rows, list):
            issues.append("resolved 须是数组")
        else:
            for row in rows:
                if (not isinstance(row, dict) or not str(row.get("id") or "").strip()
                        or not isinstance(row.get("handled"), bool)):
                    issues.append("resolved 的每一项须有 id 与布尔值 handled")
    return issues


def _validate_merge(data: dict) -> list[str]:
    return _has_problem_rows(data, allow_empty=True)


def _validate_responses(ids: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("responses")
        if not isinstance(rows, list):
            return ["responses 须是数组"]
        if any(not isinstance(row, dict) for row in rows):
            return ["responses 的每一项须是对象"]
        if {str(row.get("id")) for row in rows} != set(ids):
            return [f"responses 须恰好覆盖这些意见：{ids}"]
        issues: list[str] = []
        for row in rows:
            if not isinstance(row.get("accepted"), bool):
                issues.append(f"{row['id']}：accepted 须是布尔值")
            elif row["accepted"] is False and not str(row.get("reason") or "").strip():
                issues.append(f"{row['id']}：不采纳必须写明理由")
            asks = row.get("ask_requester")
            if asks is not None and (not isinstance(asks, list)
                                     or not all(isinstance(x, str) for x in asks)):
                issues.append(f"{row['id']}：ask_requester 须是字符串数组")
        return issues

    return validate


def _validate_answers(count: int) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("answers")
        if not isinstance(rows, list) or len(rows) != count:
            return [f"answers 须恰好包含 {count} 项，逐条对应问题"]
        return [f"第 {position + 1} 条回答缺少 text"
                for position, row in enumerate(rows)
                if not isinstance(row, dict)
                or not isinstance(row.get("text"), str) or not row["text"].strip()]

    return validate


def _validate_rulings(ids: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("rulings")
        if not isinstance(rows, list):
            return ["rulings 须是数组"]
        if any(not isinstance(row, dict) for row in rows):
            return ["rulings 的每一项须是对象"]
        if {str(row.get("id")) for row in rows} != set(ids):
            return [f"rulings 须恰好覆盖这些意见：{ids}"]
        issues: list[str] = []
        for row in rows:
            if not isinstance(row.get("keep"), bool):
                issues.append(f"{row['id']}：keep 须是布尔值")
            if not str(row.get("note") or "").strip():
                issues.append(f"{row['id']}：note 不能为空")
        return issues

    return validate


def _validate_verified(ids: list[str]) -> Validator:
    def validate(data: dict) -> list[str]:
        rows = data.get("verified")
        if not isinstance(rows, list):
            return ["verified 须是数组"]
        if any(not isinstance(row, dict) for row in rows):
            return ["verified 的每一项须是对象"]
        if {str(row.get("id")) for row in rows} != set(ids):
            return [f"verified 须恰好覆盖这些意见：{ids}"]
        return [f"{row['id']}：fixed 须是布尔值" for row in rows
                if not isinstance(row.get("fixed"), bool)]

    return validate
