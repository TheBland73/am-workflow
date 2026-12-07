"""运行期 kind 的唯一投影：类型键 → ``Node.type``。

P1-4 之前，「节点是什么」有两处手写来源：模板 / 计划提交里同时写旧 ``type``
（PASS / AGENT / VERIFY / MEETING …）与类型键，两边可以互相矛盾，读侧只好靠优先级
去猜。现在只允许写类型键，kind 由这张表投影出来。

``Node.type`` 仍然保留：调度（REVIEW 回退）、人工门判定（HUMAN_GATE）、会议视图
（MEETING）读的都是 kind，不是键。它是投影，不是第二个真相——任何写入方都不再
自己决定 kind，只调 :func:`kind_for`。

表与 ``dispatch.LEGACY`` 必须一致（``tests/test_kinds.py`` 卡住）。唯一歧义是
``core.checkpoint``：旧表里 RESTORE 与 CHECKPOINT 都指向它，这里取 CHECKPOINT；
调度侧只比较 REVIEW / HUMAN_GATE / MEETING / AGENT，两者等价。

P2-1：这张表不再是手写清单——它从 ``presets.PRESET_LEGACY_KINDS`` 派生，与预设登记处
同源；``KEY_BY_KIND`` 仍是反查表（RESTORE 不是类型，只能留在这里）。
"""

from __future__ import annotations

from typing import Any

from app.engine.node_types.presets import PRESET_LEGACY_KINDS

# 类型键在 config 里的字段名。只在这里出现一次：写侧统一走 with_key()，
# 免得字段名散落到十几个 dict 字面量里（漂移指标按字面量出现次数计）。
KEY_FIELD = "type_key"

# 类型键 -> kind。用户自建类型可以不在这里：它们没有旧 kind，由调用方给 fallback。
KIND_BY_KEY: dict[str, str] = dict(PRESET_LEGACY_KINDS)

# kind -> 类型键。只给「旧定义只写了 kind、没写键」的兜底用；同一个 kind 有多个键时
# 取历史上模板一直在用的那一个（VERIFY 取 verify.command，不是 gate.traceability）。
KEY_BY_KIND: dict[str, str] = {
    "PASS": "core.pass",
    "AGENT": "agent.task",
    "VERIFY": "verify.command",
    "REVIEW": "agent.review",
    "TASKGRAPH": "core.taskgraph",
    "DECISION": "core.decision",
    "CHECKPOINT": "core.checkpoint",
    "RESTORE": "core.checkpoint",
    "GROUP": "group.stage",
    "MEETING": "meeting.protocol",
    "HUMAN_GATE": "gate.human",
}


def kind_for(key: str, fallback: str = "") -> str:
    """类型键 → 旧 kind；没有映射（用户自建类型）时返回 ``fallback``。"""
    return KIND_BY_KEY.get(str(key or "").strip(), str(fallback or ""))


def with_key(config: dict[str, Any], key: str) -> dict[str, Any]:
    """把类型键并进 config（不改原 dict）；写侧唯一的组装入口。"""
    return {KEY_FIELD: key, **config}


def key_for(kind: str) -> str:
    """旧 kind → 类型键；认不出来就返回空串，由调用方决定怎么报错。"""
    return KEY_BY_KIND.get(str(kind or "").strip().upper(), "")
