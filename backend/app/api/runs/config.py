"""配置与模板面：运行配置读写、模板详情、成员校验。"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.schemas import RunConfigPatch
from app.conversation.policy import reset_policy_cache
from app.db.base import session_scope
from app.db.models import (
    Run,
)
from app.engine.params import apply_run_config, run_of, validate_run_config
from app.engine.roster import roster_errors
from app.engine.templates import (
    workflow_definition,
)

from .run_payload import (
    EDITABLE_RUN_STATUSES,
    _merge_run_config,
    _run_or_404,
    router,
)


def _roster_errors(config: dict) -> list[str]:
    """名单校验：实现已搬到 `backend/app/engine/roster.py`（W3-2 下沉的配套）。

    保留这个名字与本模块的再导出，因为 `backend/app/api/group_meetings/create.py:83`
    与 `backend/app/api/runs/__init__.py:38` 都以 `_roster_errors` 引用它。
    """
    return roster_errors(config)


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
