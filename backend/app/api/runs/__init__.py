"""运行 API 门面：router、共享辅助、以及被打桩的两个端点。

`add_run_material` 与 `create_run` 必须留在这里：`backend/tests/test_run_config.py`
用 `monkeypatch.setattr("app.api.runs.save_material", broken)` 打桩，而被调用的
`save_material` 只有在与本模块同一命名空间里才会被替换到。
"""

from __future__ import annotations

import shutil

from fastapi import HTTPException

from app import storage
from app.api.schemas import MaterialIn, RunIn
from app.artifacts.store import write_artifact
from app.config import settings
from app.db.base import session_scope
from app.db.models import Run, Workflow, new_run_id
from app.engine.events import emit
from app.engine.materials import (
    check_materials,
    free_material_name,
    save_material,
)
from app.engine.orchestrator import orchestrator
from app.engine.params import apply_run_config, validate_run_config
from app.engine.templates import instantiate_nodes, workflow_definition

from .common import (
    EDITABLE_RUN_STATUSES,
    _iso,
    _merge_run_config,
    _run_dict,
    _run_or_404,
    router,
)
from .config import _roster_errors


@router.post("/runs", status_code=201)
async def create_run(payload: RunIn) -> dict:
    """新建运行。配置与背景材料先全部校验，有任何不合法都不建运行。"""
    try:
        definition = workflow_definition(payload.template_key)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if payload.config is not None and not isinstance(payload.config, dict):
        raise HTTPException(400, "运行级配置须是对象")
    config = payload.config or {}
    used: set[str] = set()
    materials: list[tuple[str, str]] = []
    for index, item in enumerate(payload.materials):
        name = item.name.strip()
        if not name:
            name = free_material_name(used, index + 1)
        used.add(name)
        materials.append((name, item.content))
    errors = (validate_run_config(definition, config) + _roster_errors(config)
              + check_materials(materials))
    if errors:
        raise HTTPException(400, "运行级配置不合法：" + "；".join(errors))
    run_id = new_run_id()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == payload.template_key).one_or_none()
        if wf is None:
            raise HTTPException(400, "工作流模板尚未初始化")
        s.add(Run(id=run_id, workflow_id=wf.id, status="created", idea_text=payload.idea,
                  budget_tokens=payload.budget_tokens or settings.default_budget_tokens,
                  config_json=config))
    try:
        instantiate_nodes(run_id, definition)
        apply_run_config(run_id, definition, config)   # 生效参数写进会议节点
        for name, content in materials:
            save_material(run_id, name, content)
        record = write_artifact(run_id, "idea", payload.idea, created_by="user",
                               inputs=[], status="approved")
        await emit(run_id, "run_created", None,
                   {"run_id": run_id, "template": payload.template_key,
                    "idea": payload.idea[:500]})
        await emit(run_id, "artifact_written", None, record)
        orchestrator.start(run_id)
    except Exception as exc:
        # 建运行后的任何一步失败都不能留下一个可被恢复流程拉起的 created 运行
        with session_scope() as s:
            row = s.get(Run, run_id)
            if row is not None:
                row.status = "failed"
                row.error = f"创建运行失败：{exc}"[:2000]
        shutil.rmtree(storage.run_dir(run_id), ignore_errors=True)
        try:
            await emit(run_id, "run_error", None, {"error": f"创建运行失败：{exc}"[:500]})
        except Exception:  # 事件写不进去也不能盖住原始错误
            pass
        raise
    return {"run": _run_dict(_reload_run(run_id))}


def _reload_run(run_id: str) -> Run:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(500, "运行创建后读不到")
        return run


@router.post("/runs/{run_id}/materials", status_code=201)
def add_run_material(run_id: str, payload: MaterialIn) -> dict:
    _run_or_404(run_id)
    try:
        return save_material(run_id, payload.name.strip(), payload.content)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# 端点装载顺序 = 下面的 import 顺序
from . import control as control  # noqa: E402
from . import crud as crud  # noqa: E402
from . import events as events  # noqa: E402
from . import materials as materials  # noqa: E402
from . import metrics as metrics  # noqa: E402
from . import review as review  # noqa: E402
from .metrics import run_metrics  # noqa: E402

__all__ = [
    "EDITABLE_RUN_STATUSES",
    "_iso",
    "_merge_run_config",
    "_roster_errors",
    "_run_dict",
    "_run_or_404",
    "add_run_material",
    "control",
    "create_run",
    "crud",
    "events",
    "materials",
    "metrics",
    "review",
    "router",
    "run_metrics",
    "save_material",
]
