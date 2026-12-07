"""Fork：从一条已有运行另起一条新的运行。

为什么需要它（P1-1）：一条运行建起来的那一刻拓扑就定格了（`engine/snapshot.py`），
运行期只读快照。所以「运行到一半想换图」没有第二条路——只能 fork：新运行按当时的真相
重新定格一份快照，旧运行保持它自己的那张图跑到终态。这样「运行中改图」在结构上不可能，
而不是靠调用方自觉。

语义边界（写死，别扩）：

- 复制的是**输入**：模板、想法、运行级配置、预算、计划挂链（plan_id / plan_version）；
- 不复制**过程**：节点状态、attempt 记录、产物与背景材料都不跟过来——fork 出来的是
  一条新运行，从第一波重新开始跑；
- 不覆盖任何东西：原运行的行、快照、事件流一个字节都不动。
"""

from __future__ import annotations

from fastapi import HTTPException

from app.db.base import session_scope
from app.db.models import Run, Workflow
from app.engine import run_create as run_create_engine
from app.engine.materials import save_material

from .common import _run_dict, router


@router.post("/runs/{run_id}/fork", status_code=201)
async def fork_run(run_id: str) -> dict:
    """按原运行的输入另起一条运行，返回新运行的读模型。"""
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "运行不存在")
        workflow = s.get(Workflow, run.workflow_id) if run.workflow_id else None
        template_key = workflow.template_key if workflow is not None else None
        idea = run.idea_text or ""
        config = dict(run.config_json or {})
        budget_tokens = run.budget_tokens or None
        plan_id = run.plan_id
        plan_version = run.plan_version

    if not template_key:
        raise HTTPException(400, "运行没有关联工作流模板，无法 fork")

    try:
        new_id = await run_create_engine.create_run(
            template_key=template_key,
            idea=idea,
            budget_tokens=budget_tokens,
            config=config,
            materials=[],
            save_material=save_material,
        )
    except run_create_engine.RunCreateError as exc:
        raise HTTPException(400, exc.message) from exc

    with session_scope() as s:
        row = s.get(Run, new_id)
        if row is None:
            raise HTTPException(500, "fork 后读不到新运行")
        if plan_id:
            row.plan_id = plan_id
            row.plan_version = plan_version
        payload = _run_dict(row)
    return {"run": payload, "forked_from": run_id}
