"""控制族角色处理器：入口出口 + 分支/并行/汇合/循环/子流程。

这一族角色的共同点：**它们不做业务判定，只决定"下一步去哪、并发几路、何时放行"**。
因此它们的输出以 ``RoleResult.route`` 为主，不靠抛异常表达分支——抛异常是"失败"，
而"走另一条边"不是失败。

分工边界（本文件最容易画错的三处）：

- ``route`` vs ``decision_mode``：``route`` 读数据做比较，产出一条出边；``decision_mode``
  读等级产出一张策略表，**不改图结构**，也不产出出边。
- ``join`` vs ``merger``：``join`` 只判闸（到齐没有），不改数据；``merger`` 一定产出
  一份合并后的工件（去重/并集/投票），它是会改数据的。
- ``loop``：三个出口——条件满足、达到 ``max_iterations``、以及"没给 body_to 又没退出"
  视为配置错误。循环自己不做进度判断，进度交给上游 gate/supervisor。

所有配置缺失一律返回 ``verdict="fail"`` 的 ``RoleResult``（让编排器走重试→升级），
``RoleError`` 只留给真正的编程错误。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.roles.spec import RoleContext, RoleResult

from .fanout import (
    fanout_handler,
    join_handler,
)
from .flows import (
    decision_mode_handler,
    end_handler,
    pass_handler,
    route_handler,
    start_handler,
)
from .loops import (
    loop_handler,
    supervisor_handler,
)
from .merge import (
    merger_handler,
)
from .subflow import (
    subflow_handler,
)

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# ---------------- 注册表 ----------------
HANDLERS: dict[str, Handler] = {
    "start": start_handler,
    "end": end_handler,
    "pass": pass_handler,
    "route": route_handler,
    "decision_mode": decision_mode_handler,
    "fanout": fanout_handler,
    "join": join_handler,
    "merger": merger_handler,
    "loop": loop_handler,
    "supervisor": supervisor_handler,
    "subflow": subflow_handler,
}