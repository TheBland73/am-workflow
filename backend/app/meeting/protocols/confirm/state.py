"""确认协议 / 纯查询与表格格式化：只读 store 与工件，不写状态、不调模型。"""
from __future__ import annotations

from app.artifacts.store import latest_artifact, parse_front_matter, read_artifact
from app.conversation.builder import Segment
from app.engine.runners import NodeFailureError
from app.meeting import confirm_rules, render, review_rules, store
from app.meeting.calls import meeting_input_budget

from .constants import _FAIL_KINDS, _RANK, KIND_NAMES, MODE_NAMES, RESULT_NAMES


def _flow(mtg) -> int:
    """确认轮次：第一次确认、每次带着反馈续开或从等待返工恢复都加一。"""
    return mtg.meeting_round()


def _done(mtg, step: str) -> bool:
    return (mtg.state().get("done") or {}).get(step) == _flow(mtg)


def _mark(mtg, step: str) -> None:
    done_map = dict(mtg.state().get("done") or {})
    done_map[step] = _flow(mtg)
    mtg.set_state(done=done_map)


def _finish_step(mtg, step: str, **changes) -> None:
    """产物与完成标记一次写完：崩溃重试不会把同一批条目写两遍。"""
    done_map = dict(mtg.state().get("done") or {})
    done_map[step] = _flow(mtg)
    mtg.set_state(done=done_map, **changes)


def _items(mtg) -> list[dict]:
    return list(mtg.state().get("items") or [])


def _chair(mtg) -> dict:
    rows = mtg.participants("chair")
    if not rows:
        raise NodeFailureError("需求确认会议缺少评审主席，无法继续", fatal=True)
    return rows[0]


def _checkers(mtg) -> list[dict]:
    return mtg.participants("checker")


def _quality_reviewers(mtg) -> list[dict]:
    return mtg.participants("quality_reviewer")


def _discussion(mtg) -> dict | None:
    return store.latest_meeting(mtg.run_id, "discussion")


def _review_meeting(mtg) -> dict | None:
    return store.latest_meeting(mtg.run_id, "review")


def _ledger_points(mtg) -> list[dict]:
    meeting = _discussion(mtg)
    return store.list_decision_points(meeting["id"]) if meeting else []


def _spec_text(mtg) -> str:
    raw = read_artifact(mtg.run_id, "requirement")
    return parse_front_matter(raw)[1].strip() if raw else ""


def _baseline_lines(mtg) -> str:
    """报告里写清"这份结论是对着哪一版需求、哪一版账本得出的"。

    没有基线，事后既证明不了结论有效，也说不清下一轮该改哪儿：
    评审意见里"报告未写需求版本"这类意见就是缺这一节。
    """
    record = latest_artifact(mtg.run_id, "requirement") or {}
    points = _ledger_points(mtg)
    closed = confirm_rules.closed_points(points)
    requirements = confirm_rules.parse_requirements(_spec_text(mtg))
    lines = [
        f"- 需求规格：requirement v{record.get('version') or '—'}"
        f"（{len(requirements)} 条需求）",
        f"- 决策点账本：{len(points)} 条（已了结 {len(closed)} 条）",
        f"- 核对轮次：第 {_flow(mtg)} 轮",
    ]
    return "\n".join(lines)


def _spec_bodies(text: str) -> dict:
    return {item["id"]: item["body"] for item in confirm_rules.parse_requirements(text)}


def _closed_indexes(points: list[dict]) -> list[str]:
    return [point["index"] for point in confirm_rules.closed_points(points)]


def _indexes_line(verb: str, indexes: list[str]) -> str:
    return f"\n\n必须{verb}这些决策点：" + "、".join(indexes) + "。"


def _where(item: dict) -> str:
    parts = []
    if item.get("requirement"):
        parts.append(f"需求 {item['requirement']}")
    if item.get("index"):
        parts.append(f"决策点 {item['index']}")
    return "、".join(parts) or "—"


def _cell(value) -> str:
    text = str(value or "").replace("|", "/").replace("\n", " ").strip()
    return text or "—"


def _next_number(items: list[dict], last_items: list[dict]) -> int:
    numbers = []
    for item in list(items) + list(last_items):
        value = str(item.get("id") or "")
        if value.startswith("C") and value[1:].isdigit():
            numbers.append(int(value[1:]))
    return max(numbers, default=0) + 1


def _items_text(items: list[dict]) -> str:
    lines = []
    for item in items:
        label = KIND_NAMES.get(item.get("kind"), item.get("kind") or "")
        location = _where(item)
        line = f"- {item.get('id', '')} [{label}] "
        line += f"{location}：" if location != "—" else ""
        line += item.get("problem") or ""
        if item.get("suggestion"):
            line += f"。建议：{item['suggestion']}"
        lines.append(line)
    return "\n".join(lines)


def _blocking(items: list[dict], line: str) -> list[dict]:
    limit = _RANK.get(line, _RANK["major"])
    return [item for item in items
            if item.get("kind") in _FAIL_KINDS
            or (item.get("kind") == "quality"
                and _RANK.get(item.get("severity") or "minor", _RANK["minor"]) <= limit)]


def _last_items_text(mtg) -> str:
    state = mtg.state()
    last = list(state.get("last_items") or [])
    if not last:
        return "（无）"
    changed = set(state.get("changed") or [])
    lines = []
    for item in last:
        requirement = str(item.get("requirement") or "")
        if requirement:
            handled = "已改动" if requirement in changed else "未改动"
        elif item.get("origin") == "user":
            # 没落到具体需求上的用户意见：程序判定不了它是否已处理，如实说明保留在清单里
            handled = "未对应到具体需求，保留在清单里"
        elif item.get("kind") == "mechanical":
            handled = "按当前规格重新核对"
        else:
            handled = "本轮重新核对"
        label = KIND_NAMES.get(item.get("kind"), item.get("kind") or "")
        location = _where(item)
        line = f"- {item.get('id', '')} [{label}] "
        line += f"{location}：" if location != "—" else ""
        line += f"{item.get('problem') or ''}（处理情况：{handled}）"
        lines.append(line)
    return "\n".join(lines)


def _charter_dict(mtg, *, include_spec: bool = True) -> dict:
    state = mtg.state()
    sections: list[dict] = []
    if include_spec:                                  # 写预期时只看账本
        sections.append({"title": "需求规格（当前版本）", "text": _spec_text(mtg)})
    sections.append({
        "title": "决策点账本",
        "text": render.ledger_text(_ledger_points(mtg), round_no=_flow(mtg),
                                   budget=10 ** 9).rstrip()})
    if _flow(mtg) > 1:
        sections.append({"title": "上一轮的核对清单与处理情况", "text": _last_items_text(mtg)})
        sections.append({
            "title": "改动过的需求",
            "text": "\n".join(f"- {requirement}"
                              for requirement in state.get("changed") or []) or "（无）"})
    sections.append({
        "title": "参与者",
        "text": "\n".join(f"- {row['display_name']}（{MODE_NAMES.get(row['mode'], row['mode'])}）"
                          for row in mtg.participants()) or "（无）"})
    materials, _truncated = mtg.materials()
    return {"title": "需求确认会议章程", "sections": sections, "materials": materials}


def _charter(mtg, *, include_spec: bool = True) -> list[Segment]:
    return render.charter_segments(_charter_dict(mtg, include_spec=include_spec),
                                   input_budget=meeting_input_budget(mtg))


def _dedupe(rows: list[dict]) -> list[dict]:
    """同一处的发现合并：走样与遗漏按决策点，凭空新增按需求，质量意见按需求与问题。"""
    merged: dict[tuple, dict] = {}
    order: list[tuple] = []
    for row in rows:
        kind = row["kind"]
        if kind in ("distorted", "missing"):
            key = (kind, row.get("index") or "")
        elif kind == "added":
            key = (kind, row.get("requirement") or "")
        elif kind == "quality":
            key = (kind, row.get("requirement") or "", row.get("problem") or "")
        else:
            key = (kind, row.get("problem") or "")
        if key in merged:
            existing = merged[key]
            problem = row.get("problem") or ""
            if problem and problem not in existing["problem"]:
                existing["problem"] = (existing["problem"] + "；" + problem
                                       if existing["problem"] else problem)
            if not existing.get("suggestion") and row.get("suggestion"):
                existing["suggestion"] = row["suggestion"]
            continue
        merged[key] = dict(row)
        order.append(key)
    return [merged[key] for key in order]


def _program_items(mtg) -> list[dict]:
    """清单里的程序部分：机械核对、走样与遗漏、凭空新增、达到阻塞线的质量意见。"""
    state = mtg.state()
    line = str(mtg.params().get("min_blocking_severity") or "major")
    limit = _RANK.get(line, _RANK["major"])
    rows: list[dict] = []
    for finding in state.get("mechanical") or []:
        rows.append({"kind": "mechanical", "requirement": "", "index": "",
                     "severity": "blocker", "problem": str(finding), "suggestion": ""})
    for row in state.get("fidelity") or []:
        if row.get("result") in ("distorted", "missing"):
            rows.append({"kind": row["result"], "requirement": "",
                         "index": str(row.get("index") or ""), "severity": "blocker",
                         "problem": str(row.get("reason") or ""), "suggestion": ""})
    for row in state.get("added") or []:
        rows.append({"kind": "added", "requirement": str(row.get("requirement") or ""),
                     "index": "", "severity": "blocker",
                     "problem": str(row.get("reason") or ""), "suggestion": ""})
    for row in state.get("quality_issues") or []:
        severity = row.get("severity") or "minor"
        if _RANK.get(severity, _RANK["minor"]) > limit:
            continue
        rows.append({"kind": "quality", "requirement": row.get("location") or "",
                     "index": "", "severity": severity,
                     "problem": row.get("problem") or "",
                     "suggestion": row.get("suggestion") or ""})
    return _dedupe(rows)


def _fidelity_table(rows: list[dict]) -> str:
    if not rows:
        return "（无）"
    lines = ["| 决策点 | 结论 | 理由 | 核对者 |", "|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {_cell(row.get('index'))} | "
                     f"{RESULT_NAMES.get(row.get('result'), row.get('result'))} | "
                     f"{_cell(row.get('reason'))} | {_cell(row.get('checker'))} |")
    return "\n".join(lines)


def _quality_table(rows: list[dict]) -> str:
    if not rows:
        return "（无）"
    lines = ["| 需求 | 检查维度 | 级别 | 问题 | 建议 |", "|---|---|---|---|---|"]
    for row in rows:
        severity = review_rules.SEVERITY_NAMES.get(row.get("severity"), row.get("severity"))
        lines.append(f"| {_cell(row.get('location'))} | {_cell(row.get('criterion'))} | "
                     f"{severity} | {_cell(row.get('problem'))} | "
                     f"{_cell(row.get('suggestion'))} |")
    return "\n".join(lines)


def _items_table(items: list[dict]) -> str:
    if not items:
        return "（无）"
    lines = ["| 编号 | 类别 | 需求 | 决策点 | 问题 | 建议 |", "|---|---|---|---|---|---|"]
    for item in items:
        lines.append(f"| {item.get('id', '')} | "
                     f"{KIND_NAMES.get(item.get('kind'), item.get('kind'))} | "
                     f"{_cell(item.get('requirement'))} | {_cell(item.get('index'))} | "
                     f"{_cell(item.get('problem'))} | {_cell(item.get('suggestion'))} |")
    return "\n".join(lines)
