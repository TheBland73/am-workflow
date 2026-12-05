"""会议状态的只读视图与记账辅助（不调模型，不写产物）。"""
from __future__ import annotations

from collections import Counter

from app.artifacts.store import (
    parse_front_matter,
    read_artifact,
)
from app.conversation.builder import Segment
from app.engine.events import emit
from app.engine.templates import role_library, role_suits_meeting
from app.meeting import render, store
from app.meeting.calls import meeting_input_budget
from app.meeting.rules import (
    LEVEL_NAMES,
    OPEN_STATUSES,
    settle,
)

from .constants import (
    _FEEDBACK_KINDS,
    CLOSURE_TEXT,
    CONSENSUS_OPTIONS,
    MODE_NAMES,
    REASON_TEXT,
    SOURCE_NAMES,
)


def _artifact_body(run_id: str, kind: str) -> str:
    raw = read_artifact(run_id, kind)
    return parse_front_matter(raw)[1].strip() if raw else ""


def _facilitator(mtg) -> dict | None:
    return next(iter(mtg.participants("facilitator")), None)


def _proxy(mtg) -> dict | None:
    return next(iter(mtg.participants("proxy")), None)


def _proxy_needed(mtg) -> bool:
    return bool(mtg.params().get("proxy_enabled")) or mtg.decider("clarify") == "proxy"


def _points(mtg) -> list[dict]:
    return store.list_decision_points(mtg.meeting_id)


def _open_points(points: list[dict]) -> list[dict]:
    return [point for point in points if point["status"] in OPEN_STATUSES]


def _voters(mtg) -> list[int]:
    return [member["id"] for member in mtg.participants("participant")]


def _rounds_max(mtg) -> int:
    return max(1, int(mtg.params().get("rounds_max") or 20))


def _charter(mtg) -> list[Segment]:
    return render.charter_segments(mtg.meeting()["charter"],
                                   input_budget=meeting_input_budget(mtg))


def _accounted_points(mtg) -> list[dict]:
    """账本里当前还作数的表态：复议轮只认重开之后写下的表态。

    旧表态留在 history 与 stances_json 里供人回看，但不再参与结算——
    否则复议后模型漏答某个点，旧等级会把它直接判为"已一致"。
    """
    floors = {str(index): int(round_no)
              for index, round_no in (mtg.state().get("reopen_rounds") or {}).items()}
    accounted = []
    for raw_point in _points(mtg):
        floor = floors.get(raw_point["index"])
        point = raw_point
        if floor:
            point = {**raw_point, "stances": {
                pid: stance for pid, stance in (raw_point.get("stances") or {}).items()
                if int((stance or {}).get("round") or 0) >= floor}}
        accounted.append(point)
    return accounted


def _feedback_segments(mtg) -> list[Segment]:
    """用户反馈、指导语与插话：每一轮的角色都该看到，不随轮次过滤掉。"""
    return [render.turn_segment(turn)
            for turn in store.turns_upto(mtg.meeting_id, upto_round=mtg.meeting_round(),
                                         kinds=_FEEDBACK_KINDS)]


def _view(mtg, kinds: list[str] | None = None) -> list[Segment]:
    """人设之后发给模型的段：账本快照在前，用户反馈/插话随后，逐字发言最后。

    默认只带本轮的逐字发言：轮次切换时上一轮的发言由表态矩阵与交锋摘要取代（详设 §7.7）。
    `full_history` 打开时改带截至当前轮的全部发言、跨轮不清理，仅供 H1 的对照实验使用。
    """
    points = _points(mtg)
    index_of = {point["id"]: point["index"] for point in points}
    segments = [render.ledger_segment(points, round_no=mtg.meeting_round())]
    segments += _feedback_segments(mtg)
    if mtg.params().get("full_history"):
        turns = store.turns_upto(mtg.meeting_id, upto_round=mtg.meeting_round(), kinds=kinds)
    else:
        turns = store.round_turns(mtg.meeting_id, round=mtg.meeting_round(), kinds=kinds)
    for turn in turns:
        turn["decision_point"] = index_of.get(turn["decision_point_id"])
        segments.append(render.turn_segment(turn))
    return segments


def _positions(mtg) -> list[Segment]:
    return [render.turn_segment(turn)
            for turn in store.round_turns(mtg.meeting_id, round=1, kinds=["position"])]


def _stance_view(mtg) -> list[Segment]:
    """表态的上下文：账本 + 第 1 轮的全体立场 + 用户反馈（复议轮同样看得到原始立场）。"""
    return [
        render.ledger_segment(_points(mtg), round_no=mtg.meeting_round()),
        *_positions(mtg),
        *_feedback_segments(mtg),
    ]


async def _ledger_updated(mtg) -> None:
    # 载荷的形状与接口层（改名单、改决策点）共用同一份实现
    store.bump_ledger_version(mtg.meeting_id)
    await emit(mtg.run_id, "meeting_ledger_updated", mtg.node_id,
               store.ledger_snapshot(mtg.meeting_id))


def _mark(mtg, key: str) -> None:
    """记下交锋里已经完成的哪一次发言，重入时据此跳过。"""
    done = set(mtg.state().get("exchange_done") or [])
    mtg.set_state(exchange_done=sorted(done | {key}))


def _close(mtg, index: str, status: str, conclusion: str, rationale: str = "") -> None:
    for point in _points(mtg):
        if point["index"] == index:
            store.update_decision_point(point["id"], status=status, conclusion=conclusion,
                                        rationale=rationale or point["rationale"],
                                        closed_round=mtg.meeting_round())


def _conclusion_of(point: dict) -> str:
    """达成一致的决策点，结论取支持者里最常见的选择。"""
    choices = Counter((stance.get("choice") or "").strip()
                      for stance in (point.get("stances") or {}).values()
                      if stance.get("level") in (1, 2) and (stance.get("choice") or "").strip())
    return choices.most_common(1)[0][0] if choices else "见交锋摘要"


def _settle_round(mtg) -> dict:
    """一轮表态之后结算：达成一致的落盘。返回结算结果（open、agreed、changed）。

    复议轮只认重开之后写下的表态（_accounted_points），重开前的旧等级不参与结算。
    """
    points = _accounted_points(mtg)
    result = settle(points, rule=str(mtg.params().get("closure_rule") or "unanimous"),
                    voters=_voters(mtg), before=mtg.state().get("stance_snapshot"))
    by_index = {point["index"]: point for point in points}
    for index in result["agreed"]:
        point = by_index[index]
        supporters = [f"{stance.get('name')}：{stance.get('reason')}"
                      for stance in (point.get("stances") or {}).values()
                      if stance.get("level") in (1, 2) and stance.get("reason")]
        # 账本是确认会议的核对依据：截断会让下游拿着半句结论去核对，
        # 既判不了走样也补不回落点。存全文，渲染侧按需再收。
        _close(mtg, index, "agreed", _conclusion_of(point), "；".join(supporters))
    return result


def _apply_stances(mtg, participant: dict, data: dict) -> None:
    """把一次表态写进账本。表态里补充的遗漏决策点先建成新的决策点。

    崩溃重入时同一份表态会被重放：标题、提议者与轮次都相同的新决策点已经建过就复用，
    不再重复建点（否则账本里会出现同名的重复决策点）。不同参会者提同名问题、
    或同一参会者在别的轮次提的问题，仍各建各的。
    """
    by_index = {point["index"]: point for point in _points(mtg)}
    number = len(by_index) + 1
    round_no = mtg.meeting_round()
    rows = list(data["stances"])
    for extra in data.get("new_points") or []:
        title = extra["title"].strip()
        existing = next((point for point in by_index.values()
                         if (point.get("title") or "").strip() == title
                         and point.get("raised_by") == participant["display_name"]
                         and int(point.get("origin_round") or 0) == round_no), None)
        if existing is not None:
            index = existing["index"]
        else:
            index = f"D{number}"
            number += 1
            point_id = store.upsert_decision_point(
                mtg.meeting_id, index, title=title,
                question=str(extra.get("question") or ""), options_json=list(extra.get("options") or []),
                raised_by=participant["display_name"], origin_round=round_no)
            by_index[index] = {"id": point_id, "index": index, "title": title,
                               "raised_by": participant["display_name"], "origin_round": round_no}
        # 校验器允许 new_points 不带 level 或写成 null：按弃权（3）处理，落库处不会碰到 None
        level = extra.get("level")
        rows.append({"index": index, "level": 3 if level is None else level,
                     "reason": extra.get("reason", ""), "choice": extra.get("choice", "")})
    for row in rows:
        point = by_index.get(str(row.get("index")))
        if point is None:
            continue                                   # 账本里没有的编号：不计入
        store.set_stance(point["id"], participant["id"], {
            "level": int(row["level"]), "reason": str(row.get("reason") or ""),
            "choice": str(row.get("choice") or ""), "round": round_no,
            "name": participant["display_name"]})


def _can_join_discussion(role: dict) -> bool:
    """能当讨论参会者的角色：元数据标了适合讨论，或者没有标会议角色（用户自建、没填）。"""
    return role_suits_meeting(role, "discussion")


def _write_charter(mtg) -> None:
    """会议章程：整场会议不变，所有角色共用。"""
    state = mtg.state()
    params = mtg.params()
    library = {row["role_key"]: row for row in role_library()}
    roster = []
    for row in mtg.participants():
        focus = ((library.get(row["role_key"] or "") or {}).get("meta") or {}).get("description")
        roster.append(f"- {row['display_name']}（{MODE_NAMES.get(row['mode'], row['mode'])}）："
                      f"{focus or row['system_prompt'][:60]}")
    clarifications = state.get("clarifications") or []
    answered = "\n".join(
        f"- 问：{item['question']}\n  答：{item['answer']}（{SOURCE_NAMES[item['source']]}）"
        + (f"\n  出处：{str(item.get('evidence') or '')[:200]}" if item.get("evidence") else "")
        for item in clarifications) or "（没有需要澄清的问题）"
    rule = str(params.get("closure_rule") or "unanimous")
    materials, _truncated = mtg.materials()
    charter = {
        "title": "讨论会议章程",
        "sections": [
            {"title": "想法原文", "text": (mtg.ctx.idea or "").strip()},
            {"title": "想法简报", "text": state.get("brief") or ""},
            {"title": "已澄清的问题", "text": answered},
            {"title": "参会名单", "text": "\n".join(roster)},
            {"title": "闭合规则", "text": CLOSURE_TEXT.get(rule, CLOSURE_TEXT["unanimous"])},
            {"title": "轮次", "text": (
                f"讨论最多进行 {_rounds_max(mtg)} 轮；"
                f"连续 {params.get('stall_rounds') or 2} 轮没有人改变立场时，进入共识确认。")},
        ],
        "materials": materials,
    }
    store.update_meeting(mtg.meeting_id, charter_json=charter)


def _roster_description(proposed: list[dict], low: int, high: int,
                        fixed: int | None) -> str:
    lines = ["主持人提议的参会名单："]
    lines += [f"- {row['display_name']}：{row.get('reason') or ''}" for row in proposed]
    lines += ["", "用户指定了固定人数。" if fixed else f"人数要求：{low} 到 {high} 名。",
              "可以直接通过；也可以先增删角色、改人设或模型，再通过；",
              "或者驳回并写明意见，让主持人重新提议。"]
    return "\n".join(lines)


def _open_brief(point: dict) -> dict:
    stances = sorted((point.get("stances") or {}).items(), key=lambda item: int(item[0]))
    return {"index": point["index"], "title": point["title"], "question": point["question"],
            "options": list(point.get("options") or []),
            "stances": [{"name": stance.get("name"),
                         "level": LEVEL_NAMES.get(stance.get("level"), "未表态"),
                         "reason": stance.get("reason") or ""} for _, stance in stances]}


def _consensus_description(mtg, open_points: list[dict], reason: str) -> str:
    rule = str(mtg.params().get("closure_rule") or "unanimous")
    lines = [REASON_TEXT.get(reason, ""),
             f"已进行 {mtg.meeting_round()} 轮。闭合规则：{CLOSURE_TEXT.get(rule, '')}"]
    if open_points:
        lines += ["", "未了结的决策点："]
        for point in open_points:
            lines.append(f"- {point['index']} {point['title']}")
            for stance in _open_brief(point)["stances"]:
                lines.append(f"  - {stance['name']}：{stance['level']}"
                             + (f"——{stance['reason']}" if stance["reason"] else ""))
    lines += ["", "请选择："]
    lines += [f"{number}. {option['label']}：{option['description']}"
              for number, option in enumerate(CONSENSUS_OPTIONS, start=1)]
    return "\n".join(lines)
