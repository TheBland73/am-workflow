"""节点动作的共享底座：状态集合、领域异常与跨模块复用的小工具。

从 ``engine.node_actions`` 拆出（公共模块 1）；调用方仍然只认 ``engine.node_actions``，
由它把这些名字重新导出。这里刻意只放「两边都要用、且不碰 ORM 查询」的东西：
状态常量、``config_json`` 调度键、``NodeActionError`` 和几个纯函数小工具。
"""
from __future__ import annotations

from app.db.models import Node

TERMINAL_RUN_STATUS = frozenset({"finished", "failed", "stopped"})
# failed 不是"这一轮已经不可挽回"：把失败的节点修好（补任务、改配置、换角色）之后
# 应当能接着跑。只有 finished / stopped 才是真的收口——一次挂载错误把整轮锁死，
# 等于把"改完再试"这条唯一出路也堵上了。
RECOVERABLE_RUN_STATUS = frozenset({"failed"})

# config_json 中的调度状态键：人工动作不得让它们残留（§2「reset 清调度键」）。
_SCHEDULING_KEYS = ("feedback", "retry_at", "retry_count", "escalation", "escalation_reason",
                    "escalation_repeated")

# 契约 §1 常量：config_json 里由调度器独占、外部（未来的配置编辑）永不可写的键。
PROTECTED_CONFIG_KEYS = {
    "feedback",
    "retry_at",
    "retry_count",
    "escalation",
    "escalation_reason",
    "round",
    "review",
    "review_history",
}

# reset_downstream 需要重置的状态（与 gates.decide_gate reject 分支保持一致）。
_RESETTABLE_STATUSES = ("done", "failed", "waiting_human", "ready")


class NodeActionError(ValueError):
    """节点动作的领域异常：`code` 供 API 映射结构化 HTTPException。"""

    def __init__(self, code: str, message: str, hint: str | None = None,
                 details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details: dict = dict(details or {})


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _node_ref(node: Node) -> dict:
    return {"node_key": node.node_key, "name": node.name, "status": node.status}


def _children_by_key(nodes: list[Node]) -> dict[str, list[str]]:
    children: dict[str, list[str]] = {node.node_key: [] for node in nodes}
    for node in nodes:
        for dep_key in node.deps_json or []:
            if dep_key in children:
                children[dep_key].append(node.node_key)
    return children


def _clean_scheduling_config(config: dict | None) -> dict:
    """复制 config 并剔除调度状态键；执行参数（instruction/artifact/timeout_s…）原样保留。"""
    cleaned = dict(config or {})
    for key in _SCHEDULING_KEYS:
        cleaned.pop(key, None)
    return cleaned
