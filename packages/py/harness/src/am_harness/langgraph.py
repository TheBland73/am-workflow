"""LangGraphHarness：P5 阶段接入的执行内核（当前为**预留桩**）。

这里不写实现，只写清楚「将来接什么、怎么接、不能丢什么」。
保留这个文件的价值在于：接口先存在，domains 层可以照着它写测试，
不必等到内核写完才发现契约不适用。

计划映射（详见 docs/adr/0002-harness-boundary.md）
--------------------------------------------------
====================  ==========================================
现在（自研）           将来（LangGraph）
====================  ==========================================
依赖就绪调度            super-step；planner 的 wave 即 super-step
Semaphore(4) 并发闸      Send 扇出 + 图内并发
指数退避 equal jitter    add_node(retry_policy=RetryPolicy(...))
门挂起不占协程           interrupt() + Command(resume=...)
recover() 作废 attempt   AsyncSqliteSaver（thread_id = run_id）
node_attempts 收据      **保留**（LangGraph 无此账本）
validate.py 结构校验     **保留**（挂在节点出口）
门禁级联重置             **保留**（Command(goto) 不重置下游）
artifacts 版本链         **保留**（checkpoint 不是工件版本）
====================  ==========================================

实现时必须先解决的两个已知风险
------------------------------
1. ``interrupt()`` 会重放节点：恢复时节点从函数开头重新执行。
   因此门节点里 interrupt 之前**不能有副作用**（不能先写文档、先发事件）。
2. ``Send`` 扇出的分支若写同一个 state key，必须显式定义 reducer，
   否则并行结果互相覆盖。
"""

from __future__ import annotations

from am_contracts import (
    GateDecision,
    HarnessError,
    NodeInvocation,
    NodeResult,
    RecoveryReport,
)

__all__ = ["LangGraphHarness"]


class LangGraphHarness:
    """占位实现：显式失败，而不是静默返回空结果。"""

    name = "langgraph"

    def __init__(self) -> None:
        raise HarnessError(
            "LangGraphHarness 尚未接入（计划 P5）。先完成："
            "(1) Manifest 表落地 (2) 3 条黄金用例 "
            "(3) planning 层输出 GraphSpec。见 docs/adr/0002-harness-boundary.md。"
        )

    async def execute(self, call: NodeInvocation) -> NodeResult:  # pragma: no cover
        raise HarnessError("not implemented")

    async def resume(self, run_id: str, decision: GateDecision) -> None:  # pragma: no cover
        raise HarnessError("not implemented")

    async def recover(self, run_id: str | None = None) -> RecoveryReport:  # pragma: no cover
        raise HarnessError("not implemented")
