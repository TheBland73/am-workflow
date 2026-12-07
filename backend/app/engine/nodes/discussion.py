"""会议节点的执行入口：开会是一种节点行为，不是独立产品面（AGENTS.md §2 D6）。

真正的回合状态机在 `backend/app/meeting/runner.py`——`_enter` 判「新会 / 续会 / 还在等人」、
调 `protocol.run(mtg)`、把 `StepResult` 翻成节点返回值（`suspend` / `reroute` / `done`）。
那里是协议内核，`Meeting` 行、发言、门、纪要都归它管。

这里只做节点边界的**一件事**：把 `NodeContext` 交给内核，把节点返回值交回来。放在
`engine/nodes/` 是因为「会议节点怎么执行」的答案必须只有一个，且在引擎侧——不要再去
`api/` 找独立产品面。保持薄：这一层不许长业务逻辑，长出来就该落回内核。

导入写在函数体内：`engine` 只在调用点认识 `app.meeting`（分层契约见
`tools/import_direction_guard.py` 的 `engine-no-meeting` 规则）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - 仅供类型检查，运行期不导入
    from app.engine.nodes.base import NodeContext


async def run_discussion(ctx: NodeContext) -> dict:
    """执行一次会议节点（`discussion` / `review` / `confirm` 三种协议共用同一入口）。"""
    from app.meeting.runner import run_meeting

    return await run_meeting(ctx)


# 旧名字，行为与 `run_discussion` 完全一致：早期调用点写的是 `run_meeting`。
run_meeting = run_discussion
