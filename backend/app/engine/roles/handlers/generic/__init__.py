"""通用族角色的处理器注册表。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.roles.spec import RoleContext, RoleResult

from .decomposition import (
    task_decomposer_handler,
    task_graph_handler,
)
from .delivery import (
    deploy_handler,
    dev_handler,
    integration_manager_handler,
    specialist_handler,
    tool_call_handler,
)
from .governance import (
    budget_governor_handler,
    cost_governor_handler,
    eval_gate_handler,
    slo_guard_handler,
)
from .humans import (
    human_gate_handler,
    human_proxy_handler,
)
from .ops import (
    notify_handler,
    timer_wait_handler,
    trace_handler,
)
from .planning import (
    design_writer_handler,
    intake_handler,
    planner_handler,
    requirement_writer_handler,
)

Handler = Callable[[RoleContext], Awaitable[RoleResult]]


HANDLERS: dict[str, Handler] = {
    # 入口
    "intake": intake_handler,
    # 规划
    "planner": planner_handler,
    "requirement_writer": requirement_writer_handler,
    "design_writer": design_writer_handler,
    # 分解
    "task_decomposer": task_decomposer_handler,
    "task_graph": task_graph_handler,
    # 实现
    "dev": dev_handler,
    "specialist": specialist_handler,
    "tool_call": tool_call_handler,
    "integration_manager": integration_manager_handler,
    "deploy": deploy_handler,
    # 治理
    "budget_governor": budget_governor_handler,
    "cost_governor": cost_governor_handler,
    "slo_guard": slo_guard_handler,
    "eval_gate": eval_gate_handler,
    # 运维与人工
    "trace": trace_handler,
    "notify": notify_handler,
    "timer_wait": timer_wait_handler,
    "human_gate": human_gate_handler,
    "human_proxy": human_proxy_handler,
}
