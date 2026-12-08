"""编排工作台 API（ORCH-01）：Plan / 生成 / 校验 / 编辑 / 快照 / 提交。

包内分工：
  common      共享底座（router、序列化辅助、_load_plan、_section_index）
  crud        计划本体的建立、读取、归档与删除
  views       只读视图（阶段、动态、事件流）
  generation  AI 生成的后台任务、取消与结构校验
  structure   结构编辑（节点、任务、布局、依赖边）
  snapshots   版本与快照、回滚
  commit      提交成运行
  graph       手工边与图编译

`router` 只在 plan_payload 里创建一次，各子模块 `from .plan_payload import router` 后注册端点；
下面的子模块 import 顺序就是端点的注册顺序。
"""

from __future__ import annotations

# 打桩点：测试用 monkeypatch 改 `plans_api.orchestrator.start`，
# 因此这里必须暴露 orchestrator 本体（同一个单例对象）。
from app.engine.orchestrator import orchestrator

from . import commit as commit
from . import crud as crud
from . import generation as generation
from . import graph as graph
from . import snapshots as snapshots
from . import structure as structure
from . import views as views
from .plan_lookup import _load_plan
from .plan_payload import (
    EFFORT_POINTS,
    _error,
    _iso,
    _plan_dict,
    _section_index,
    _snapshot_dict,
    _task_dict,
    router,
)
from .views import _activity_lines

__all__ = [
    "EFFORT_POINTS",
    "_activity_lines",
    "_error",
    "_iso",
    "_load_plan",
    "_plan_dict",
    "_section_index",
    "_snapshot_dict",
    "_task_dict",
    "commit",
    "crud",
    "generation",
    "graph",
    "orchestrator",
    "router",
    "snapshots",
    "structure",
    "views",
]
