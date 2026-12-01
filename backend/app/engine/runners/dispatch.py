"""入口：`execute_node` 转给 `node_types.dispatch`。"""

from __future__ import annotations

from .base import (
    NodeContext,
)


async def execute_node(ctx: NodeContext) -> dict:
    """执行一个节点。

    分发已迁到 `node_types.dispatch`：那里把 type / type_key 解析成执行原语，
    再路由到本模块的具体实现（prompt / command / fanout / condition / noop）。
    本函数只保留入口，方便调用方与测试保持原签名。
    """
    from app.engine.node_types.dispatch import dispatch

    return await dispatch(ctx)
