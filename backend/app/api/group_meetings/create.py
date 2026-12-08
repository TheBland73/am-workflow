"""创建面：参数校验、运行配置落库。"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.runs import _roster_errors, create_run
from app.api.schemas import RunIn
from app.db.base import session_scope
from app.db.models import (
    Run,
)
from app.engine.materials import check_materials, free_material_name
from app.engine.params import validate_run_config
from app.engine.templates import workflow_definition

from .meeting_defaults import (
    DEFAULT_CHECKPOINTS,
    GROUP_TEMPLATE_KEY,
    router,
)
from .models import (
    GroupMeetingIn,
    GroupParamsIn,
)
from .points import (
    CLOSURE_ALIASES,
)
from .stage import (
    _current_meeting,
    _gate_status_of,
    _node_status_of,
    _requirement_ready,
    derive_stage,
)


def _build_config(payload: GroupMeetingIn) -> dict:
    """组会请求 → run 级配置。

    形状按契约 §2.2-B：顶层放 level / checkpoints / params / rosters 供前端回读；
    真正生效的位置是 ``automation.level`` 与 ``automation.checkpoints``（见 engine/params.py），
    所以两处都写，避免读的人分不清哪份是真的。
    """
    params_in = payload.params or GroupParamsIn()
    discussion: dict = {}
    if params_in.rounds_max is not None:
        discussion["rounds_max"] = params_in.rounds_max
    if params_in.closure_rule is not None:
        raw = str(params_in.closure_rule)
        discussion["closure_rule"] = CLOSURE_ALIASES.get(raw, raw)
    if params_in.proxy_enabled is not None:
        discussion["proxy_enabled"] = params_in.proxy_enabled
    review: dict = {}
    if params_in.reviewers_min is not None:
        review["reviewers_min"] = params_in.reviewers_min
    if params_in.reviewers_max is not None:
        review["reviewers_max"] = params_in.reviewers_max
    params: dict = {}
    if discussion:
        params["discussion"] = discussion
    if review:
        params["review"] = review
    checkpoints = dict(DEFAULT_CHECKPOINTS)
    config: dict = {
        "level": payload.level,
        "checkpoints": checkpoints,
        "automation": {"level": payload.level, "checkpoints": dict(checkpoints)},
    }
    if params:
        config["params"] = params
    role_keys: list[str] = []
    for member in payload.members:
        if member.role_key not in role_keys:
            role_keys.append(member.role_key)
    if role_keys:
        config["rosters"] = {"participants": {"role_keys": role_keys}}
    return config


def _create_errors(definition: dict, config: dict, materials: list[tuple[str, str]]) -> list[str]:
    """与 POST /runs 同一条校验链：配置 → 名单 → 材料。"""
    return (validate_run_config(definition, config) + _roster_errors(config)
            + check_materials(materials))


@router.post("/group-meetings", status_code=201)
async def create_group_meeting(payload: GroupMeetingIn) -> dict:
    try:
        definition = workflow_definition(GROUP_TEMPLATE_KEY)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    config = _build_config(payload)
    used: set[str] = set()
    materials: list[tuple[str, str]] = []
    for index, item in enumerate(payload.materials):
        name = item.name.strip() or free_material_name(used, index + 1)
        used.add(name)
        materials.append((name, item.content))
    errors = _create_errors(definition, config, materials)
    if errors:
        raise HTTPException(400, "运行级配置不合法：" + "；".join(errors))
    snapshot = await create_run(RunIn(
        idea=payload.idea, template_key=GROUP_TEMPLATE_KEY, budget_tokens=payload.budget_tokens,
        config=config, materials=payload.materials))
    run_id = snapshot["run"]["id"]
    meeting = _current_meeting(run_id)
    with session_scope() as s:
        run = s.get(Run, run_id)
        node_status = _node_status_of(s, [run_id])[run_id]
        gate_status = _gate_status_of(s, [run_id])[run_id]
        requirement_ready = run_id in _requirement_ready(s, [run_id])
        run_status = run.status if run is not None else ""
    return {
        "run_id": run_id,
        "stage": derive_stage(run_status=run_status, node_status=node_status,
                              gate_status=gate_status, requirement_ready=requirement_ready),
        "meeting_id": meeting["id"] if meeting else None,
    }
