"""唯一的内核装配点：把「一次节点尝试由谁执行」缝进 ``am_harness``。

P1-4 起内核只有一个，且没有开关：``AM_KERNEL`` 已删除，``legacy`` 内核已删文件。
LangGraph 只管「这次尝试怎么跑、门怎么挂起」，真正干活的是后端的
``nodes.execute_node``；这两半必须有人缝起来，那就是本模块。

全仓只有这里调 ``register``：换内核实现、换节点实现都改这一处。别在别处再装配一遍——
两处装配就是两套行为，等于把刚删掉的「双内核」换个马甲加回来。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: 唯一内核在注册表里的名字。没有第二候选，也没有环境变量能改它。
KERNEL = "langgraph"

_INSTALLED = False


async def _node_impl(call: Any) -> Any:
    """内核回调：契约的 ``NodeInvocation`` → 后端 ``NodeContext`` → 契约 ``NodeResult``。

    两个模块都按属性取用（``nodes.execute_node`` / ``harness_adapter.*``）：测试打桩换的
    是模块属性，绑死的局部引用会让打桩静默失效。
    """
    from app.engine import harness_adapter, nodes as runners

    result = await runners.execute_node(harness_adapter.to_context(call))
    return harness_adapter.to_node_result(result)


def _build_kernel() -> Any:
    from am_harness.langgraph import LangGraphHarness

    return LangGraphHarness(node_impl=_node_impl)


def install() -> str:
    """装配一次（幂等），返回当前内核名。

    缺依赖时按「内核装不上」抛 ``HarnessError``：装不上就让启动期与用例当场红，
    而不是让「装了新内核但其实走老路」这种事故只在日志里露一半。
    """
    global _INSTALLED
    from am_harness import kernel_name, register

    if not _INSTALLED:
        register(KERNEL, _build_kernel)
        _INSTALLED = True
        logger.info("执行内核已装配：%s → nodes.execute_node", KERNEL)
    return kernel_name()
