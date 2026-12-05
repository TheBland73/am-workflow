"""运行配置里「名单」与「席位契约」那一块的校验。

名单：点名的人必须在、且得适合这场会。
席位契约（``config["seat_map"]``，形状见 engine/seats.py）：四席的成员名单、评审席下限，
以及每个点名的角色是否真的存在、是否坐得进那一席。

从 `backend/app/api/runs/config.py` 搬下来的：建运行的编排已经下沉到
`backend/app/engine/run_create.py`，而编排需要这段校验，engine 不能反向 import api。
api 侧仍以 `_roster_errors` 的名字再导出，打桩点与调用点都不用动。
"""

from __future__ import annotations

from app.db.base import session_scope
from app.db.models import AgentTemplate
from app.engine.seats import SEAT_VERSION
from app.engine.templates import role_suits_meeting

_ROSTER_MEETINGS = {"participants": "discussion", "reviewers": "review"}

_MEETING_LABELS = {"discussion": "讨论", "review": "评审"}

#: 席位契约里除 chair（可为空）之外必须点名的两个确认席
_CONFIRM_SEATS = (("checker", "核对"), ("quality", "质量"))


def roster_errors(config: dict) -> list[str]:
    """名单与席位契约的校验：先看名单（原有规则），再看 seat_map 的完整性。

    两段互不依赖：名单为空也照样校验席位契约；历史 run 没有 seat_map 就原样放行。
    """
    return _roster_key_errors(config) + _seat_errors(config)


def _roster_key_errors(config: dict) -> list[str]:
    """名单里点名的角色必须存在，并且适合这一组对应的会议（参会者→讨论、评审者→评审）。

    结构不合法时交给 validate_rosters，这里不再二次崩溃。
    """
    rosters = config.get("rosters")
    if not isinstance(rosters, dict):
        return []
    wanted = [key for group in rosters.values() if isinstance(group, dict)
              for key in (group.get("role_keys") if isinstance(group.get("role_keys"), list) else [])
              if isinstance(key, str) and key]
    if not wanted:
        return []
    with session_scope() as s:
        metas = {row[0]: (row[1] or {}) for row in
                 s.query(AgentTemplate.role_key, AgentTemplate.meta_json)
                 .filter(AgentTemplate.role_key.in_(wanted)).all()}
    errors = [f"角色模板不存在：{key}" for key in wanted if key not in metas]
    for group, meeting in _ROSTER_MEETINGS.items():
        item = rosters.get(group)
        keys = item.get("role_keys") if isinstance(item, dict) else None
        if not (isinstance(keys, list) and keys):
            continue
        for key in keys:
            if not isinstance(key, str) or not key or key not in metas:
                continue                       # 不存在已单独报告
            if not role_suits_meeting({"meta": metas[key]}, meeting):
                errors.append(f"不适合参加{_MEETING_LABELS[meeting]}会议：{key}")
    return errors


def _seat_keys(group, label: str, *, required: bool) -> tuple[list[str], list[str]]:
    """取一席的成员名单；required 为真时至少要有一个。返回 (名单, 错误)。"""
    keys = group.get("members") if isinstance(group, dict) else None
    if not isinstance(keys, list) or any(not isinstance(key, str) or not key for key in keys):
        return [], [f"席位契约的{label}席成员须是字符串数组"]
    if required and not keys:
        return [], [f"席位契约的{label}席须点名至少一个角色"]
    return keys, []


def _seat_role_errors(named: list[str], members: list[str], reviewers: list[str]) -> list[str]:
    """点名的角色都得在库里；讨论/评审席还得各自适合那一类会议。"""
    if not named:
        return []
    with session_scope() as s:
        metas = {row[0]: (row[1] or {}) for row in
                 s.query(AgentTemplate.role_key, AgentTemplate.meta_json)
                 .filter(AgentTemplate.role_key.in_(named)).all()}
    errors = [f"席位契约里的角色不存在：{key}" for key in named if key not in metas]
    for keys, meeting in ((members, "discussion"), (reviewers, "review")):
        for key in keys:
            if key in metas and not role_suits_meeting({"meta": metas[key]}, meeting):
                errors.append(f"席位契约里的角色不适合参加{_MEETING_LABELS[meeting]}会议：{key}")
    return errors


def _review_min_errors(review: dict, reviewers: list[str], *, shape_ok: bool) -> list[str]:
    """评审席下限须是 1..99 的整数，且契约里列出的评审者不能少于它。"""
    value = review.get("min")
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 99:
        return ["席位契约的评审席人数下限须是 1 到 99 的整数"]
    if shape_ok and len(reviewers) < value:
        return [f"席位契约与评审名单冲突：评审席需要 {value} 人，契约里只有 {len(reviewers)} 人"]
    return []


def _seat_errors(config: dict) -> list[str]:
    """席位契约的完整性；版本不认（历史 run、手写配置）时一律放行，走 legacy 推演。"""
    plan = config.get("seat_map")
    if not isinstance(plan, dict) or plan.get("version") != SEAT_VERSION:
        return []
    discussion, review, confirm = plan.get("discussion"), plan.get("review"), plan.get("confirm")
    confirm = confirm if isinstance(confirm, dict) else {}
    members, errors = _seat_keys(discussion, "讨论", required=True)
    reviewers, review_errors = _seat_keys(review, "评审", required=False)
    errors += review_errors
    named: list[str] = [*members, *reviewers]
    for seat, label in _CONFIRM_SEATS:
        key = confirm.get(seat)
        if isinstance(key, str) and key.strip():
            named.append(key.strip())
        else:
            errors.append(f"席位契约的{label}席须点名一个角色")
    chair = confirm.get("chair")
    if isinstance(chair, str) and chair.strip():
        named.append(chair.strip())            # 主席可空；点名了就得存在
    errors += _seat_role_errors(list(dict.fromkeys(named)), members, reviewers)
    errors += _review_min_errors(review if isinstance(review, dict) else {},
                                 reviewers, shape_ok=not review_errors)
    return errors
