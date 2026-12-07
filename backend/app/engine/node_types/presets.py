"""预设表：``type_key`` 只是「六原语之一 + 一份默认参数」的名字。

D8 / 红线 8：**不为新能力新增节点类型**。节点形态收敛到 ``KINDS`` 的六个原语，
类型之间的差异只允许出现在三处：

1. 原语（``kind``，决定调度语义：exec / control / wait / fanout / subflow / group）；
2. 默认参数（``config`` / 端口 / 状态声明，来自目录声明）；
3. 同一原语下的业务实现（``handler``，见下）。

这张表是「类型键 → 预设」的唯一登记处：``catalog.BUILTIN_TYPES`` 由它派生，
``kinds.KIND_BY_KEY``（旧 ``Node.type`` 投影）也从这里取，``registry.resolve`` 先查它。

两个刻意保留的「参数而非类型」：

- ``agent.task`` 与 ``agent.review`` 都是 ``exec`` 原语，差别是 handler
  （``doc_or_dev`` / ``review``）与状态声明。分派按 handler 名查表，不再比较类型键。
- ``verify.command`` 带 ``capability="verify"``：失败分类与证据收集按**能力标签**判定
  （``orchestrator/repair.is_verify_node`` 里的前缀判断该按标签走，见遗留清单）。

新增能力时先问：能不能只加一个预设参数？不能，就去写 ADR（作业书 §7 判据表）。
"""

from __future__ import annotations

from typing import Any

from app.engine.node_types.catalog import BUILTIN_TYPES, KINDS

#: 六个执行原语，顺序即 ``KINDS`` 的登记顺序（不要新增第七个）。
PRIMITIVES: tuple[str, ...] = tuple(KINDS)

#: 原语名的缺省参数：新计划可以直接把 ``exec`` / ``wait`` 这类原语名当类型写，
#: 差异全部走节点 config。它们不入库（``type_key`` 是声明，不是数据行）。
PRIMITIVE_DEFAULTS: dict[str, dict[str, str]] = {
    "exec": {"executor_key": "prompt", "name": "执行", "description": "按节点参数执行一次：模型、命令或角色由 config 决定。"},
    "control": {"executor_key": "condition", "name": "控制", "description": "只做判定与放行，不产出业务产物。"},
    "wait": {"executor_key": "manual", "name": "等待", "description": "等外部输入：人工放行或定时到达。"},
    "fanout": {"executor_key": "fanout", "name": "扇出", "description": "把一份输入拆成多条并行支路。"},
    "subflow": {"executor_key": "subflow", "name": "子流程", "description": "调用另一份工作流定义，按它的终态决定本节点。"},
    "group": {"executor_key": "noop", "name": "分组", "description": "只做聚合与分组，不执行任何动作。"},
}

#: 同一原语下的业务实现名。dispatch 按名字查 `PROMPT_IMPLS`，不再写类型键 if/elif。
#: 空串 = 该原语只有一个实现（prompt 的默认实现是文档类 agent）。
PRESET_HANDLERS: dict[str, str] = {
    "agent.task": "doc_or_dev",
    "agent.review": "review",
}

#: 语义能力标签：引擎侧（失败分类、证据收集）按标签判定，不按类型名前缀猜。
PRESET_CAPABILITIES: dict[str, str] = {
    "verify.command": "verify",
}

#: 旧 ``Node.type`` 投影（``kinds.KIND_BY_KEY`` 的唯一来源）。只覆盖历史上写过
#: 显式 kind 的类型；其余 61 个内置类型没有旧 kind，读侧用 fallback。
#: 与 ``dispatch.LEGACY`` 必须一致（``tests/test_kinds.py`` 卡住）。
PRESET_LEGACY_KINDS: dict[str, str] = {
    "core.pass": "PASS",
    "agent.task": "AGENT",
    "verify.command": "VERIFY",
    "gate.traceability": "VERIFY",
    "agent.review": "REVIEW",
    "core.taskgraph": "TASKGRAPH",
    "core.decision": "DECISION",
    "core.checkpoint": "CHECKPOINT",
    "group.stage": "GROUP",
    "meeting.protocol": "MEETING",
    "gate.human": "HUMAN_GATE",
}


def _spec(item: dict[str, Any]) -> dict[str, Any]:
    """把一条内置声明补成预设实例：声明本身 + 同一原语下的实现名与能力标签。"""
    key = str(item["type_key"])
    return {
        **item,
        "handler": PRESET_HANDLERS.get(key, ""),
        "capability": PRESET_CAPABILITIES.get(key, ""),
        "legacy_kind": PRESET_LEGACY_KINDS.get(key, ""),
    }


#: 预设表：``type_key -> (原语, 预设实例)``。叶一：key 只在这里登记一次，
#: 其余模块按它查，不再各自维护一份类型清单。
PRESETS: dict[str, tuple[str, dict[str, Any]]] = {
    str(item["type_key"]): (str(item["kind"]), _spec(item)) for item in BUILTIN_TYPES
}


def preset(key: str) -> tuple[str, dict[str, Any]] | None:
    """查预设：命中返回 ``(原语, 实例)``，没有返回 ``None``（用户自建类型走库）。"""
    return PRESETS.get(str(key or "").strip())


def primitive_of(key: str) -> str:
    """预设 → 原语；用户自建类型返回空串（调用方按库里的 ``kind`` 处理）。"""
    hit = preset(key)
    return hit[0] if hit else ""


def handler_for(key: str) -> str:
    """同一原语下的业务实现名；没有预设或该原语只有一个实现时返回空串。"""
    hit = preset(key)
    return str(hit[1]["handler"]) if hit else ""


def capability_for(key: str) -> str:
    """语义能力标签（``verify`` …）；没有标签返回空串。"""
    hit = preset(key)
    return str(hit[1]["capability"]) if hit else ""


def legacy_kind_for(key: str) -> str:
    """旧 ``Node.type`` 投影；没有旧 kind 返回空串。"""
    hit = preset(key)
    return str(hit[1]["legacy_kind"]) if hit else ""


def primitive_names() -> tuple[str, ...]:
    """六个原语的类型名（可直接当 ``type_key`` 写进新计划）。"""
    return PRIMITIVES


def is_primitive(key: str) -> bool:
    return str(key or "").strip() in PRIMITIVE_DEFAULTS


__all__ = [
    "PRESETS",
    "PRESET_CAPABILITIES",
    "PRESET_HANDLERS",
    "PRESET_LEGACY_KINDS",
    "PRIMITIVES",
    "PRIMITIVE_DEFAULTS",
    "capability_for",
    "handler_for",
    "is_primitive",
    "legacy_kind_for",
    "preset",
    "primitive_names",
    "primitive_of",
]
