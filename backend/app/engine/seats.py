"""席位的推演：一场组会到底需要哪些人、现在有哪些人、缺的那一位该从哪补。

这个模块是「建会前预演」「建会时写契约」「运行期降级」三处共用的唯一真源，
engine 层不 import api 也不 import meeting（两边都可以反过来 import 它）。

契约（写进 run 配置的 `seat_map`）：

    {
      "version": 1,
      "discussion": {"min": 3, "members": ["dev", "design", "task_breaker"]},
      "review":     {"min": 2, "members": ["dev", "design"],
                     "source": "planned"},      # planned / inherited / filled / borrowed
      "confirm":    {"chair": "review_chair", "checker": "dev", "quality": "task_breaker"},
      "gaps": [{"seat": "review", "need": 2, "have": 1, "fix": ["qa", "security"]}]
    }

`review.min` 取 `params.review.reviewers_min`（0 视作 1：评审协议里的下限本来就至少 1 人）；
`review.members` 只放**具备评审能力**的角色，运行时若一个都没有，协议会退化成「继承讨论会
参与者」，那种情况由 `review.source = "inherited"` 标出来，别当成已满足。
"""

from __future__ import annotations

from app.engine.params import effective_params
from app.engine.templates import role_library, role_suits_meeting

SEAT_VERSION = 1

SEAT_KEYS = ("discussion", "review", "checker", "quality")

SEAT_LABELS = {"discussion": "讨论", "review": "评审", "checker": "核对", "quality": "质量"}

#: 补人顺序：工程视角先上，能挑刺的排前面（与评审协议的 `_FILL_ORDER` 同口径）
_FILL_ORDER = ("dev", "design", "task_breaker", "qa", "security", "ops_cost",
               "architect", "business", "ux")

#: 讨论席缺人时的推荐顺序：先把能动手的三席补上
_DISCUSSION_FIX = ("dev", "design", "task_breaker", "architect", "qa")

#: 参数表读不到时的兜底（与 templates/group_meeting.json 的默认值一致）
_FALLBACK_PARAMS = {
    "discussion": {"participants_min": 3, "participants_max": 5, "proxy_enabled": False},
    "review": {"reviewers_min": 0, "reviewers_max": 0},
}


def _params_of(definition: dict | None, config: dict) -> dict:
    """生效参数；没有模板定义时用兜底默认值叠加运行级覆盖（预览借口可能拿不到模板）。"""
    if isinstance(definition, dict) and definition.get("params"):
        effective = effective_params(definition, config)
        return {section: dict(values) for section, values in effective.items()}
    overrides = config.get("params")
    overrides = overrides if isinstance(overrides, dict) else {}
    merged: dict = {}
    for section, values in _FALLBACK_PARAMS.items():
        row = dict(values)
        extra = overrides.get(section)
        if isinstance(extra, dict):
            row.update({key: value for key, value in extra.items()
                        if key in row and value is not None})
        merged[section] = row
    return merged


def _requested_roles(config: dict) -> list[str]:
    """请求里点名的讨论会参与者：顺序保留、去重、丢空串。"""
    rosters = config.get("rosters")
    group = rosters.get("participants") if isinstance(rosters, dict) else None
    keys = group.get("role_keys") if isinstance(group, dict) else None
    if not isinstance(keys, list):
        return []
    ordered: list[str] = []
    for key in keys:
        text = str(key or "").strip()
        if text and text not in ordered:
            ordered.append(text)
    return ordered


def _requested_reviewers(config: dict) -> list[str]:
    rosters = config.get("rosters")
    group = rosters.get("reviewers") if isinstance(rosters, dict) else None
    keys = group.get("role_keys") if isinstance(group, dict) else None
    if not isinstance(keys, list):
        return []
    ordered: list[str] = []
    for key in keys:
        text = str(key or "").strip()
        if text and text not in ordered:
            ordered.append(text)
    return ordered


def _meta(row: dict) -> dict:
    meta = row.get("meta")
    return meta if isinstance(meta, dict) else {}


def can_review(row: dict) -> bool:
    return role_suits_meeting(row, "review")


def can_discuss(row: dict) -> bool:
    return role_suits_meeting(row, "discussion")


def _rank(library: list[dict], values: tuple[str, ...], skip: set[str],
          predicate) -> list[str]:
    """在角色库里按给定顺序挑还能补的人（最多返回全部符合的，调用方再截断）。"""
    by_key = {row["role_key"]: row for row in library if isinstance(row.get("role_key"), str)}
    picked: list[str] = []
    for key in values:
        row = by_key.get(key)
        if row is None or key in skip or not predicate(row):
            continue
        picked.append(key)
        skip.add(key)
    for row in library:
        key = row.get("role_key")
        if not isinstance(key, str) or key in picked or key in skip or not predicate(row):
            continue
        picked.append(key)
    return picked


def _quality_order(library: list[dict], reviewer_keys: list[str], skip: set[str]) -> str | None:
    by_key = {row["role_key"]: row for row in library if isinstance(row.get("role_key"), str)}
    for key in reviewer_keys:
        if key in by_key and key not in skip:
            return key
    candidates = _rank(library, _FILL_ORDER, set(skip), can_review)
    return candidates[0] if candidates else None


def build_seat_plan(config: dict, definition: dict | None = None,
                    library: list[dict] | None = None) -> dict:
    """按运行级配置与角色库推演席位。纯函数：不写库，可被预览接口反复调用。"""
    config = config if isinstance(config, dict) else {}
    rows = library if isinstance(library, list) else role_library()
    by_key = {row["role_key"]: row for row in rows if isinstance(row.get("role_key"), str)}
    params = _params_of(definition, config)
    discussion_params = params.get("discussion") or {}
    review_params = params.get("review") or {}

    members = [key for key in _requested_roles(config) if key in by_key]
    discussion_min = max(1, int(discussion_params.get("participants_min") or 1))

    reviewers = [key for key in _requested_reviewers(config) if key in by_key]
    capable = [key for key in members if can_review(by_key[key])]
    if reviewers:
        review_source = "planned"
    elif capable:
        reviewers = list(capable)
        review_source = "inherited"
    else:
        reviewers = []
        review_source = "empty"
    review_min = max(1, int(review_params.get("reviewers_min") or 0))

    proxy_enabled = bool(discussion_params.get("proxy_enabled"))
    checker: str | None = None
    if proxy_enabled and "requester_proxy" in by_key:
        checker = "requester_proxy"
    elif members:
        checker = members[0]
    quality = _quality_order(rows, reviewers, skip={checker} if checker else set())
    chair = "review_chair" if "review_chair" in by_key else None

    plan: dict = {
        "version": SEAT_VERSION,
        "discussion": {"min": discussion_min, "members": members},
        "review": {"min": review_min, "members": reviewers, "source": review_source},
        "confirm": {"chair": chair, "checker": checker, "quality": quality},
        "gaps": [],
    }

    gaps: list[dict] = []
    if len(members) < discussion_min:
        gaps.append({
            "seat": "discussion", "need": discussion_min, "have": len(members),
            "fix": _rank(rows, _DISCUSSION_FIX, set(members), can_discuss)[:3],
        })
    if len(reviewers) < review_min:
        gaps.append({
            "seat": "review", "need": review_min, "have": len(reviewers),
            "fix": _rank(rows, _FILL_ORDER, set(reviewers) | set(members), can_review)[:3],
        })
    if not checker:
        gaps.append({"seat": "checker", "need": 1, "have": 0,
                     "fix": _rank(rows, ("facilitator",), set(), can_discuss)[:1]})
    if not quality:
        gaps.append({"seat": "quality", "need": 1, "have": 0,
                     "fix": _rank(rows, _FILL_ORDER, set(reviewers), can_review)[:1]})
    plan["gaps"] = gaps
    return plan


def plan_of(config: dict, definition: dict | None = None,
            library: list[dict] | None = None) -> dict:
    """取运行级席位契约；没有或版本不认（历史 run、直接写库的脚本）就现推一份。"""
    config = config if isinstance(config, dict) else {}
    stored = config.get("seat_map")
    if isinstance(stored, dict) and int(stored.get("version") or 0) == SEAT_VERSION:
        return stored
    return build_seat_plan(config, definition, library)


def seat_gaps(plan: dict) -> list[dict]:
    gaps = plan.get("gaps") if isinstance(plan, dict) else None
    return gaps if isinstance(gaps, list) else []


def _join(keys: list) -> str:
    return "、".join(str(key) for key in keys if key) or "（无）"


def explain(plan: dict) -> str:
    """给人和给前端看的一句话：缺口 + 建议补谁。已满足时返回空串。"""
    parts: list[str] = []
    for gap in seat_gaps(plan):
        seat = str(gap.get("seat") or "")
        label = SEAT_LABELS.get(seat, seat or "席位")
        need = gap.get("need")
        have = gap.get("have")
        fix = gap.get("fix") or []
        if fix:
            parts.append(f"{label}席缺 {max(0, int(need or 0) - int(have or 0))}"
                         f"（现有 {have}，需 {need}），建议补 {_join(fix[:3])}")
        else:
            parts.append(f"{label}席缺 {max(0, int(need or 0) - int(have or 0))}"
                         f"（现有 {have}，需 {need}）")
    return "；".join(parts)


def summary(plan: dict) -> list[dict]:
    """四格卡片：每席现在几人、需要几人、够不够。"""
    plan = plan if isinstance(plan, dict) else {}
    discussion = plan.get("discussion") or {}
    review = plan.get("review") or {}
    confirm = plan.get("confirm") or {}
    gap_seats = {str(gap.get("seat")) for gap in seat_gaps(plan)}
    rows: list[dict] = []
    for seat in SEAT_KEYS:
        if seat == "discussion":
            have = len(discussion.get("members") or [])
            need = int(discussion.get("min") or 0)
            members = list(discussion.get("members") or [])
        elif seat == "review":
            have = len(review.get("members") or [])
            need = int(review.get("min") or 0)
            members = list(review.get("members") or [])
        else:
            key = "checker" if seat == "checker" else "quality"
            have = 1 if confirm.get(key) else 0
            need = 1
            members = [confirm.get(key)] if confirm.get(key) else []
        rows.append({"seat": seat, "label": SEAT_LABELS[seat], "have": have, "need": need,
                     "ok": seat not in gap_seats, "members": members})
    return rows
