"""席位降级链：会议节点选人不足时按「计划 → 继承 → 补齐 → 借用」凑人，并留痕。

评审、核对、质量、讨论四个席位在运行期共用这一处入口：

  L1 planned    运行级席位契约（`seat_map`）里点名的角色仍然存在、且适配该会议
  L2 inherited  从上游会议（讨论会）的名册里继承
  L3 filled     从角色库按偏好顺序补齐
  L4 borrowed   主持人 / 评审主席兼任；再不行返回空名单，由调用方决定是否 fatal

以前的写法是「多数票不满就 `NodeFailureError(fatal=True)`」，一次选人失误会把整次运行打断；
现在一律降级继续，每次降级落一条 `seat_degrade` 自动决策留痕（同一会议同一席同一档只落一次，
节点重入不会重复落门），并给出一句可以写进纪要的中文说明。
"""

from __future__ import annotations

from collections.abc import Callable

from app.engine import params as engine_params
from app.engine.seats import SEAT_LABELS, can_discuss, can_review, plan_of
from app.engine.templates import role_library, role_suits_meeting
from app.meeting import store
from app.meeting.checkpoints import record_auto_decision

#: 四档来源，按降级程度从轻到重排列
LEVELS = ("planned", "inherited", "filled", "borrowed")

#: 补齐顺序：与 engine.seats 的 `_FILL_ORDER` 同口径，工程视角先上、能挑刺的排前面
_FILL_ORDER = ("dev", "design", "task_breaker", "qa", "security", "ops_cost",
               "architect", "business", "ux")

#: 讨论席缺人时的推荐顺序：先把能动手的三席补上
_DISCUSSION_FIX = ("dev", "design", "task_breaker", "architect", "qa")

#: 各席位的参会者模式（写库时用）
_SEAT_MODES = {"discussion": "participant", "review": "reviewer",
               "checker": "checker", "quality": "quality_reviewer"}


def _library(library=None) -> dict[str, dict]:
    """角色库统一成 {role_key: 行}；接受调用方已经查好的 list 或 dict。"""
    if isinstance(library, dict):
        return {str(key): row for key, row in library.items() if isinstance(row, dict)}
    rows = library if isinstance(library, list) else role_library()
    return {str(row["role_key"]): row for row in rows if isinstance(row, dict) and row.get("role_key")}


def _plan(mtg) -> dict:
    """运行级席位契约：会话带 definition() 就用它，否则从运行记录里取模板定义。"""
    getter = getattr(mtg, "definition", None)
    definition = getter() if callable(getter) else None
    if not isinstance(definition, dict) or not definition:
        definition = engine_params.definition_of(mtg.run_id)
    return plan_of(mtg.run_config(), definition)


def _params(mtg) -> dict:
    params = mtg.params()
    return params if isinstance(params, dict) else {}


def _member(row: dict, mode: str) -> dict:
    """角色库行或参会者行统一成席位成员：调用方直接拿它建参会者，不用再猜键名。"""
    return {"role_key": row.get("role_key"),
            "display_name": row.get("display_name") or row.get("name") or row.get("role_key"),
            "system_prompt": row.get("system_prompt") or "",
            "model_id": row.get("model_id"),
            "mode": mode}


def _members(rows, mode: str) -> list[dict]:
    return [_member(row, mode) for row in rows]


def _names(members: list[dict]) -> str:
    labels = [str(row.get("role_key") or row.get("display_name") or "") for row in members]
    return "、".join(label for label in labels if label) or "（无）"


def _trim(rows: list[dict], *, count: int, limit: int) -> list[dict]:
    """运行级固定人数先截一刀，`reviewers_max` 再封一次顶（0 都表示不限制）。"""
    if count:
        rows = rows[:count]
    if limit:
        rows = rows[:limit]
    return rows


def _fill(library: dict[str, dict], rows: list[dict], *, order: tuple[str, ...], mode: str,
          room: int, predicate: Callable[[dict], bool], skip: set[str] | None = None) -> list[dict]:
    """从角色库按偏好顺序补人：先按 order 里的键，其余按库内顺序，最多补 room 个。"""
    if room <= 0:
        return list(rows)
    picked = {str(row.get("role_key")) for row in rows}
    rest = [row for key, row in library.items()
            if key not in picked and key not in (skip or set()) and predicate(row)]

    def rank(row: dict) -> tuple[int, str]:
        key = str(row.get("role_key") or "")
        return (order.index(key) if key in order else len(order), key)

    return [*rows, *(_member(row, mode) for row in sorted(rest, key=rank)[:room])]


def _first(library: dict[str, dict], keys: tuple[str, ...]) -> dict | None:
    for key in keys:
        if key in library:
            return library[key]
    return None


# ---------------- 讨论席 ----------------
def _resolve_discussion(mtg, plan: dict, library: dict[str, dict]) -> tuple[list[dict], str, str]:
    """讨论会本身是第一个会，没有上游可继承：名册对得上就算计划内，对不上就算沿用现有参会者。"""
    label = SEAT_LABELS["discussion"]
    section = plan.get("discussion") or {}
    planned = [str(key) for key in (section.get("members") or [])]
    minimum = max(1, int(section.get("min") or 1))
    have = _members(mtg.participants("participant"), "participant")
    keys = {str(row.get("role_key")) for row in have}
    if have and set(planned) <= keys and len(have) >= minimum:
        return have, "planned", ""
    if have:
        return have, "inherited", (
            f"{label}席原定 {minimum} 人，实际只有 {_names(have)}，按现有参会者继续进行")
    filled = _fill(library, [], order=_DISCUSSION_FIX, mode="participant",
                   room=minimum, predicate=can_discuss)
    if filled:
        return filled, "filled", f"{label}席原定 {minimum} 人，从角色库补齐为 {_names(filled)}"
    borrowed = _first(library, ("facilitator", "review_chair"))
    if borrowed is not None:
        members = _members([borrowed], "participant")
        return members, "borrowed", f"{label}席无人可用，主持人兼任 {_names(members)}"
    return [], "borrowed", f"{label}席无人可用"


# ---------------- 评审席 ----------------
def _inherit_reviewers(mtg) -> list[dict]:
    """讨论会的参会者，按名册顺序；没有讨论会就是空名单。"""
    discussion = store.latest_meeting(mtg.run_id, "discussion")
    if discussion is None:
        return []
    return _members([row for row in store.list_participants(discussion["id"])
                     if row.get("mode") == "participant"], "reviewer")


def _resolve_review(mtg, plan: dict, library: dict[str, dict]) -> tuple[list[dict], str, str]:
    label = SEAT_LABELS["review"]
    params = _params(mtg)
    spec = (mtg.run_config().get("rosters") or {}).get("reviewers") or {}
    count = int(spec.get("count") or 0)
    limit = int(params.get("reviewers_max") or 0)
    minimum = max(1, int(params.get("reviewers_min") or 0))
    section = plan.get("review") or {}
    planned = [str(key) for key in (section.get("members") or [])]

    # L1：契约里点名的评审者，角色还在且适配评审会议才认
    if section.get("source") == "planned" and planned:
        valid = [library[key] for key in planned
                 if key in library and role_suits_meeting(library[key], "review")]
        picked = _trim(_members(valid, "reviewer"), count=count, limit=limit)
        if len(picked) >= minimum:
            return picked, "planned", ""

    # L2：从讨论会的参会者名册继承
    inherited = _trim(_inherit_reviewers(mtg), count=count, limit=limit)
    if len(inherited) >= minimum:
        return inherited, "inherited", (
            f"{label}席原定 {len(planned) or minimum} 人，按讨论会参与者继承为 {_names(inherited)}")

    # L3：继承下来的人留着，再从角色库补齐
    room = minimum - len(inherited)
    if limit:
        room = min(room, max(limit - len(inherited), 0))
    filled = _fill(library, inherited, order=_FILL_ORDER, mode="reviewer",
                   room=room, predicate=can_review)
    if len(filled) > len(inherited):
        return filled, "filled", (
            f"{label}席原定 {len(planned) or minimum} 人，从角色库补齐为 {_names(filled)}")
    if filled:
        return filled, "inherited", (
            f"{label}席原定 {len(planned) or minimum} 人，按讨论会参与者继承为 {_names(filled)}")

    # L4：主持人兼评审
    borrowed = _first(library, ("review_chair", "facilitator"))
    if borrowed is not None:
        members = _members([borrowed], "reviewer")
        return members, "borrowed", f"{label}席无人可用，由主持人兼任 {_names(members)}"
    return [], "borrowed", f"{label}席无人可用"


# ---------------- 核对席 ----------------
def _resolve_checker(mtg, plan: dict, library: dict[str, dict]) -> tuple[list[dict], str, str]:
    label = SEAT_LABELS["checker"]
    key = (plan.get("confirm") or {}).get("checker")
    if key in library:
        return _members([library[key]], "checker"), "planned", ""

    discussion = store.latest_meeting(mtg.run_id, "discussion")
    base = store.list_participants(discussion["id"]) if discussion else []
    inherited = _members([row for row in base if row.get("mode") in ("participant", "proxy")],
                         "checker")
    if inherited:
        return inherited, "inherited", f"{label}席未点名，按讨论会参与者继承为 {_names(inherited)}"

    proxy = library.get("requester_proxy")
    if proxy is not None:
        members = _members([proxy], "checker")
        return members, "filled", f"{label}席无人可用，从角色库补 {_names(members)}"

    borrowed = _first(library, ("facilitator", "review_chair"))
    if borrowed is not None:
        members = _members([borrowed], "checker")
        return members, "borrowed", f"{label}席无人可用，主持人兼任 {_names(members)}"
    return [], "borrowed", f"{label}席无人可用"


# ---------------- 质量席 ----------------
def _resolve_quality(mtg, plan: dict, library: dict[str, dict]) -> tuple[list[dict], str, str]:
    label = SEAT_LABELS["quality"]
    key = (plan.get("confirm") or {}).get("quality")
    if key in library:
        return _members([library[key]], "quality_reviewer"), "planned", ""

    review = store.latest_meeting(mtg.run_id, "review")
    inherited = _members([row for row in store.list_participants(review["id"])
                          if row.get("mode") == "reviewer"], "quality_reviewer") if review else []
    if inherited:
        return inherited, "inherited", f"{label}席未点名，按评审会评审者继承为 {_names(inherited)}"

    chair = library.get("review_chair")
    if chair is not None:
        members = _members([chair], "quality_reviewer")
        return members, "filled", f"{label}席无人可用，由评审主席兼任 {_names(members)}"
    capable = _fill(library, [], order=_FILL_ORDER, mode="quality_reviewer",
                    room=1, predicate=can_review)
    if capable:
        return capable, "filled", f"{label}席无人可用，从角色库补 {_names(capable)}"

    borrowed = _first(library, ("facilitator", "review_chair"))
    if borrowed is not None:
        members = _members([borrowed], "quality_reviewer")
        return members, "borrowed", f"{label}席无人可用，主持人兼任 {_names(members)}"
    return [], "borrowed", f"{label}席无人可用"


_RESOLVERS: dict[str, Callable[..., tuple[list[dict], str, str]]] = {
    "discussion": _resolve_discussion,
    "review": _resolve_review,
    "checker": _resolve_checker,
    "quality": _resolve_quality,
}


def resolve_seat(mtg, seat: str, *, library=None) -> dict:
    """按 L1→L4 解析某席的成员。

    返回 `{"seat", "members", "level", "degraded", "note"}`：`members` 是可直接建参会者的
    成员表（role_key/display_name/system_prompt/model_id/mode），`level` ∈ planned /
    inherited / filled / borrowed，`degraded` 就是 `level != "planned"`。
    """
    name = str(seat or "")
    resolver = _RESOLVERS.get(name)
    if resolver is None:
        raise ValueError(f"未知席位：{seat}")
    members, level, note = resolver(mtg, _plan(mtg), _library(library))
    return {"seat": name, "members": [dict(row) for row in members], "level": level,
            "degraded": level != "planned", "note": note}


def _summary(resolved: dict) -> dict:
    """落门时用的摘要：只留人能读的字段，别把整份成员表塞进 decision_json。"""
    return {"seat": resolved.get("seat"), "level": resolved.get("level"),
            "members": [str(row.get("role_key") or row.get("display_name") or "")
                        for row in (resolved.get("members") or [])],
            "note": resolved.get("note") or ""}


def _degraded(mtg) -> set[tuple[str, str]]:
    """已经落过门的 (席位, 档位) 集合。"""
    pairs: set[tuple[str, str]] = set()
    for item in mtg.state().get("seat_degradations") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.add((str(item[0]), str(item[1])))
    return pairs


async def record_seat_degrade(mtg, resolved: dict) -> None:
    """把一次降级落成自动决策留痕；同一会议同一席同一档只落一次，节点重入安全。"""
    if not isinstance(resolved, dict) or not resolved.get("degraded"):
        return
    seat = str(resolved.get("seat") or "")
    level = str(resolved.get("level") or "")
    seen = _degraded(mtg)
    if (seat, level) in seen:
        return
    # 先入状态再落门：重入时即便门还没落，也不会重复落第二条（宁可缺一条也不重复）
    mtg.set_state(seat_degradations=[list(pair) for pair in sorted(seen | {(seat, level)})])
    await record_auto_decision(
        mtg, "seat_degrade", decided_by="program",
        title=f"{SEAT_LABELS.get(seat, seat or '席位')}席降级",
        decision={"action": "approve", **_summary(resolved)})


def seat_notice(resolved_list) -> str:
    """把若干次解析里的说明拼成纪要可用的一段中文；没有降级就返回空串。"""
    notes = [str(item.get("note") or "").strip() for item in (resolved_list or [])
             if isinstance(item, dict) and item.get("degraded")]
    notes = [note for note in notes if note]
    return "；".join(notes) + "。" if notes else ""
