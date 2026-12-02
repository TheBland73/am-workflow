"""运行 API 门面：router、共享辅助、以及被打桩的两个端点。

`add_run_material` 与 `create_run` 必须留在这里：

- `backend/tests/test_run_config.py:310` 用 `monkeypatch.setattr("app.api.runs.save_material", broken)`
  打桩，所以本模块必须**持有一个** `save_material` 名字，并且真的把它传进编排里；
- `backend/app/api/group_meetings/create.py:7` 直接 `from app.api.runs import create_run`
  并把返回值当 `{"run": ...}` 用，所以端点本体必须在这个命名空间。

编排本身在 `backend/app/engine/run_create.py`（W3-2 下沉），这里只剩解包与异常映射。
"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.schemas import MaterialIn, RunIn
from app.db.base import session_scope
from app.db.models import Run
from app.engine import run_create as run_create_engine
from app.engine.materials import save_material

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
        run_id = await run_create_engine.create_run(
            template_key=payload.template_key,
            idea=payload.idea,
            budget_tokens=payload.budget_tokens,
            config=payload.config,
            materials=[(item.name, item.content) for item in payload.materials],
            save_material=save_material,
        )
    except run_create_engine.RunCreateError as exc:
        raise HTTPException(400, exc.message) from exc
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
