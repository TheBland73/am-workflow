"""配置与模板面：运行配置读写、模板详情、成员校验。"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.schemas import RunConfigPatch
from app.conversation.policy import reset_policy_cache
from app.db.base import session_scope
from app.db.models import (
    AgentTemplate,
    Run,
)
from app.engine.params import apply_run_config, run_of, validate_run_config
from app.engine.templates import (
    role_suits_meeting,
    workflow_definition,
)

from .common import (
    EDITABLE_RUN_STATUSES,
    _merge_run_config,
    _run_or_404,
    router,
)

_ROSTER_MEETINGS = {"participants": "discussion", "reviewers": "review"}


_MEETING_LABELS = {"discussion": "讨论", "review": "评审"}


def _roster_errors(config: dict) -> list[str]:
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


@router.get("/templates/{template_key}")
def template_detail(template_key: str) -> dict:
    """模板定义：节点、参数表（硬限、建议范围、默认值）、自动化等级预设、判据文本。"""
    try:
        return workflow_definition(template_key)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/runs/{run_id}/config")
def get_run_config(run_id: str) -> dict:
    run = _run_or_404(run_id)
    return {"run_id": run_id, "status": run["status"], "config": run["config"],
            "editable": run["status"] in EDITABLE_RUN_STATUSES}


@router.patch("/runs/{run_id}/config")
def patch_run_config(run_id: str, payload: RunConfigPatch) -> dict:
    """修改运行级配置。参数只写进还没开始的会议节点；已经开过会的节点沿用它开始时的参数。"""
    run = _run_or_404(run_id)
    if run["status"] not in EDITABLE_RUN_STATUSES:
        raise HTTPException(400, "运行级配置只能在运行开始前或有确认点挂起时修改")
    config = _merge_run_config(run["config"], payload.model_dump(exclude_unset=True))
    definition = workflow_definition(run_of(run_id)["template_key"])
    errors = validate_run_config(definition, config) + _roster_errors(config)
    if errors:
        raise HTTPException(400, "运行级配置不合法：" + "；".join(errors))
    apply_run_config(run_id, definition, config, only_pending=True)
    with session_scope() as s:
        s.get(Run, run_id).config_json = config
    reset_policy_cache(run_id)
    return {"run_id": run_id, "config": config}
