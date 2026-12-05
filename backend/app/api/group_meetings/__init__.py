"""组会 API（GML-01）门面：路由注册顺序与对外名字。

包内分工：
  common.py    router、模板键、默认检查点、事件上限
  models.py    请求体（成员 / 组会参数 / 创建组会）
  stage.py     节点状态 → 组会阶段（derive_stage 与尾部节点、人工门）
  points.py    决策点汇总（立场计数、收敛度、按会议归组）
  views.py     只读面（列表、详情、回合流水）
  create.py    创建面（参数校验 + 落库）
  plan.py      计划面（从组会生成 / 重编译计划）
  delete.py    删除面（清理运行目录与关联记录）

导入 `.views` 等子模块的顺序即路由注册顺序：list → create → detail → plan → turns → delete。
`DEFAULT_CHECKPOINTS` 在 common.py 定义，这里再导出，供调用方与测试读取。
"""
from __future__ import annotations

from . import create as create
from . import delete as delete
from . import models as models
from . import plan as plan
from . import points as points
from . import seat_preview as seat_preview
from . import stage as stage
from . import views as views
from .common import DEFAULT_CHECKPOINTS as DEFAULT_CHECKPOINTS
from .common import EVENT_LIMIT as EVENT_LIMIT
from .common import GROUP_TEMPLATE_KEY as GROUP_TEMPLATE_KEY
from .common import LIST_TEMPLATE_KEYS as LIST_TEMPLATE_KEYS
from .common import router as router

__all__ = [
    "DEFAULT_CHECKPOINTS",
    "EVENT_LIMIT",
    "GROUP_TEMPLATE_KEY",
    "LIST_TEMPLATE_KEYS",
    "router",
]
