"""运行配置里"名单"那一块的校验：点名的人必须在、且得适合这场会。

从 `backend/app/api/runs/config.py` 搬下来的：建运行的编排已经下沉到
`backend/app/engine/run_create.py`，而编排需要这段校验，engine 不能反向 import api。
api 侧仍以 `_roster_errors` 的名字再导出，打桩点与调用点都不用动。
"""

from __future__ import annotations

from app.db.base import session_scope
from app.db.models import AgentTemplate
from app.engine.templates import role_suits_meeting

_ROSTER_MEETINGS = {"participants": "discussion", "reviewers": "review"}

_MEETING_LABELS = {"discussion": "讨论", "review": "评审"}


def roster_errors(config: dict) -> list[str]:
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
