"""Change Team Configuration 引擎：角色实例化与资源分配（团队配置设计）。

三件事：

1. **角色实例化**：把一份计划的每个节点（``PlanNode``）变成一个「谁、用哪个模型、
   拿多少资源」的分配行（``RoleAssignment``）；
2. **异构模型防御**：判定族（judge）的节点故意绑不同模型/不同供应商，
   避免单模型盲区被同源评审放大；``heterogeneity()`` 把它算成 0-100 分与发现项；
3. **运行期落地**：``apply()`` 把分配写进 run 节点 ``config_json.team``，
   执行器按节点绑定的模型跑（``pool.pick_node_model``）。

不做的事：不碰 HTTP（那是 ``api/team.py``）、不碰 ORM 关系（只用普通列）、
不在连接池 size=1 的前提下嵌套会话。

拆分后的分工（``_iso`` 等私有函数也一并再导出，调用方一律走包属性）：

- ``model_resolve.py``  策略与家族常量、模型解析、家族默认值；
- ``picker.py``  候选池、打分器 ``_Picker``、同质度；
- ``assign.py``  装配：``instantiate`` / ``_assignment_for_node`` / ``apply``；
- ``serialize.py`` 面向前端的分配与团队摘要形状；
- ``plan.py``    计划级读写：读/建/改计划团队。
"""

from __future__ import annotations

from . import assign as assign
from . import model_resolve as model_resolve
from . import picker as picker
from . import plan as plan
from . import serialize as serialize
from .assign import _assignment_for_node, apply, instantiate
from .model_resolve import (
    _FALLBACK_RESOURCES,
    _FAMILY_BY_TYPE,
    _RESOURCES,
    DEFAULT_STRATEGY,
    FAMILIES,
    STRATEGIES,
    _iso,
    family_defaults,
    family_for,
    model_index,
    normalize_strategy,
    resolve_model,
)
from .picker import _model_providers, _Picker, candidates, heterogeneity, resources_for
from .plan import (
    copy_from,
    ensure_team_for_plan,
    set_defaults,
    set_family_defaults,
    team_for_plan,
)
from .serialize import serialize_assignment, serialize_team, summaries

__all__ = [
    "DEFAULT_STRATEGY",
    "FAMILIES",
    "STRATEGIES",
    "_FALLBACK_RESOURCES",
    "_FAMILY_BY_TYPE",
    "_RESOURCES",
    "_Picker",
    "_assignment_for_node",
    "_iso",
    "_model_providers",
    "apply",
    "candidates",
    "copy_from",
    "ensure_team_for_plan",
    "family_defaults",
    "family_for",
    "heterogeneity",
    "instantiate",
    "model_index",
    "normalize_strategy",
    "resolve_model",
    "resources_for",
    "serialize_assignment",
    "serialize_team",
    "set_defaults",
    "set_family_defaults",
    "summaries",
    "team_for_plan",
]
