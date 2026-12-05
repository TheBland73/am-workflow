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
from app.engine.seats import build_seat_plan, explain
from app.engine.templates import workflow_definition

from .common import (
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


def _preset_deciders(definition: dict, level: str) -> dict:
    """某个自动化等级的确认点预设（浅拷贝），给前端与其它读取点回读用。

    等级不存在时返回空字典：那种情况由 ``validate_run_config`` 报「未知的自动化等级」，
    这里不再造一份假的回显。
    """
    levels = definition.get("automation_levels")
    preset = levels.get(level) if isinstance(levels, dict) else None
    return dict(preset) if isinstance(preset, dict) else {}


def _build_config(payload: GroupMeetingIn) -> dict:
    """组会请求 → run 级配置。

    形状按契约 §2.2-B：顶层放 level / checkpoints / params / rosters 供前端回读；
    真正生效的位置是 ``automation.level`` 与 ``automation.checkpoints``（见 engine/params.py）。
    顶层 ``checkpoints`` 只是「该等级预设解析结果」的回显，建会接口拿到模板后再填
    （``_preset_deciders``）；``automation.checkpoints`` 只放**显式覆盖** —— 建会表单
    没有逐点覆盖，所以是空表，否则会把等级预设盖掉。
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
        "automation": {"level": payload.level, "checkpoints": {}},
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
    # 顶层 checkpoints 只是回显：换成这个等级预设解析出来的判定者表；
    # 真正生效的仍是 automation.level + automation.checkpoints（本次没有显式覆盖）。
    config["checkpoints"] = _preset_deciders(definition, payload.level)
    plan = build_seat_plan(config, definition)
    config["seat_map"] = plan
    rosters = config.setdefault("rosters", {})
    if (isinstance(rosters, dict) and "reviewers" not in rosters
            and plan["review"]["members"]):
        # 用户没点名评审者：把推演出的评审席写成名单，运行期协议不用再猜
        rosters["reviewers"] = {"role_keys": list(plan["review"]["members"])}
    used: set[str] = set()
    materials: list[tuple[str, str]] = []
    for index, item in enumerate(payload.materials):
        name = item.name.strip() or free_material_name(used, index + 1)
        used.add(name)
        materials.append((name, item.content))
    errors = _create_errors(definition, config, materials)
    if errors:
        raise HTTPException(400, "运行级配置不合法：" + "；".join(errors))
    if plan["gaps"]:
        raise HTTPException(400, "成员席位不足：" + explain(plan))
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
