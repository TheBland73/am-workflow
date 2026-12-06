"""Harness 边界契约。

Harness = 「把一张已经编译好的图跑完」的能力。

它**与业务语义无关**：不校验 EARS、不知道评审分级、不决定重跑范围、
不生成工件正文。这些属于 domains/*。

它**只负责**：调度、并发、超时、重试、持久化、中断挂起、崩溃恢复。

实现进度
--------
- ``LegacyHarness``   ：包装 ``app.engine.runners.execute_node``，行为与现在逐字等价
- ``LangGraphHarness``：P5 阶段接入，见 ``docs/adr/0002-harness-boundary.md``
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "GateDecision",
    "GraphSpec",
    "Harness",
    "HarnessError",
    "HarnessEvent",
    "HarnessResult",
    "NodeInvocation",
    "NodeResult",
    "NodeStatus",
    "ReasonCode",
    "RecoveryReport",
    "RunSpec",
    "TaskHarness",
    "TaskSpec",
]


class NodeStatus(StrEnum):
    """节点一次尝试的终态。与现有 nodes.status 取值保持一致。"""

    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    WAITING_HUMAN = "waiting_human"
    CANCELLED = "cancelled"


class ReasonCode(StrEnum):
    """失败/干预的结构化原因。

    文本是给人看的，枚举是给统计与自动决策用的。
    「env_error 占比 30%」这种结论只能来自枚举，不能来自自然语言。
    """

    SPEC_AMBIGUITY = "spec_ambiguity"
    TEST_FAILURE = "test_failure"
    ENV_ERROR = "env_error"
    BUDGET_EXCEEDED = "budget_exceeded"
    REVIEW_BLOCKER = "review_blocker"
    MODEL_ERROR = "model_error"
    TOOL_ERROR = "tool_error"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class HarnessError(RuntimeError):
    """Harness 层不可恢复错误（配置错、实现缺失）。"""


@dataclass(frozen=True, slots=True)
class NodeInvocation:
    """一次节点执行的全部输入。

    字段与 ``app.engine.runners.NodeContext`` 一一对应，
    适配层只做字段搬运，不做语义转换——这样它才可能逐字等价。
    """

    run_id: str
    node_id: int
    node_key: str
    type: str
    type_key: str = ""
    name: str = ""
    phase: str = ""
    attempt_id: int = 0
    attempt_no: int = 1
    feedback: str | None = None
    idea: str = ""
    config: Mapping[str, Any] = field(default_factory=dict)
    assignee: Mapping[str, Any] = field(default_factory=dict)
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NodeResult:
    """一次尝试的产出。只回传「结论 + 指针」，不回传工件正文。

    正文永远落在 artifacts/ 与文档里；harness 的返回值里出现大段文本，
    等于把 checkpoint 变成数据库，这是必须避免的。

    ``payload`` 是**不透明透传位**：放「结论之外、内核不认识」的后端分叉数据——
    评审 ``verdict``、返工 ``reroute``、``restore_to``、门的 ``suspended``/``checkpoint``，
    以及 ``artifact`` 记录本身（它比 ``artifact_kind`` 多整条版本链，压成字符串就丢了）。
    内核只搬运不解释；折回 dict 时 payload 优先、契约字段只做兜底，搬运因此可逆。
    """

    status: NodeStatus
    summary: str = ""
    artifact_kind: str | None = None
    artifact_version: int | None = None
    tokens: int = 0
    cost_usd: float = 0.0
    elapsed_s: float = 0.0
    reason_code: ReasonCode | None = None
    error: str | None = None
    #: 不透明透传位，内容由后端定义，内核不得解释（见类文档）。
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GraphSpec:
    """编译产物：一张不可变的图。

    由 planning 层从模板/计划编译得到，harness 只消费不修改。
    ``nodes`` 与 ``edges`` 用普通 dict/list 承载，避免契约层认识领域模型。
    """

    template_key: str
    nodes: tuple[Mapping[str, Any], ...] = ()
    edges: tuple[Mapping[str, Any], ...] = ()
    phases: tuple[Mapping[str, Any], ...] = ()
    definition_hash: str = ""


@dataclass(frozen=True, slots=True)
class RunSpec:
    """一次运行的声明。"""

    run_id: str
    graph: GraphSpec
    params: Mapping[str, Any] = field(default_factory=dict)
    budget_tokens: int = 0


@dataclass(frozen=True, slots=True)
class GateDecision:
    """人对门的裁决。驳回必须带 target_node，否则级联重置无从计算。"""

    gate_id: int
    action: str  # approve | reject | edit_and_approve | delegate
    feedback: str | None = None
    target_node: str | None = None
    edited_body: str | None = None
    # 「改完再通过」要把正文写成哪个工件：旧内核按 kind 找版本链，
    # 所以必须和 edited_body 一起给；只给正文不给 kind 无法落盘。
    artifact_kind: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """启动恢复的结果，用于日志与 /metrics。"""

    runs_scanned: int = 0
    attempts_voided: int = 0
    nodes_requeued: int = 0
    gates_pending: int = 0
    notes: tuple[str, ...] = ()


@runtime_checkable
class Harness(Protocol):
    """执行内核的唯一接口。

    约束（写进 ADR，改动需评审）：
    1. ``execute`` 必须幂等：同一 (run_id, node_id, attempt_no) 重入不得产生两份工件。
    2. ``execute`` 不得读写业务判定（评审分级、EARS 校验在 domains 层）。
    3. ``resume`` 只处理「人工门放行」与「外部事件到达」，**不承担重算**。
       重算走 invalidate + rerun，两者语义不同，不可合并。
    """

    name: str

    async def execute(self, call: NodeInvocation) -> NodeResult:
        """执行一个节点的一次尝试。"""
        ...

    async def resume(self, run_id: str, decision: GateDecision) -> None:
        """处理人工门的裁决并继续运行。"""
        ...

    async def recover(self, run_id: str | None = None) -> RecoveryReport:
        """作废未回执 attempt、把节点退回 pending、恢复待决门。幂等。"""
        ...


# ---------------------------------------------------------------------------
# 外部 harness 契约（P1-5）：把「agent 怎么干活」交给外部 CLI
#
# 上面那组是**图执行内核**的契约（谁编译图、谁管 checkpoint）。
# 这一组是**任务执行者**的契约（谁真的去改文件）：窄到只剩「发任务、收结果」。
# 两者刻意分开——合在一起就会有人把 agent 循环塞回 harness 包（红线 5）。
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """发给外部 agent 的一份任务书。

    刻意只有最小集：``prompt`` 要做什么、``cwd`` 在哪做、``allowed_tools`` 许用哪些工具、
    ``timeout_s`` 最多多久、``env`` 追加环境变量、``expect`` 期望产物的自然语言描述
    （只进提示词，不做机器校验）。图、节点、门、状态 key 一律不进这里。
    """

    prompt: str
    cwd: str
    allowed_tools: tuple[str, ...] = ()
    timeout_s: float = 900.0
    env: Mapping[str, str] = field(default_factory=dict)
    expect: str = ""


@dataclass(frozen=True, slots=True)
class HarnessEvent:
    """外部 agent 事件流的一行，已归一化。

    ``kind`` 是适配器定义的稳定词表：``session`` / ``turn`` / ``message`` /
    ``tool_call`` / ``tool_result`` / ``log`` / ``error``。``raw`` 保留原始行，
    便于对账；正文只在 ``payload`` 里。
    """

    kind: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    raw: str = ""


@dataclass(frozen=True, slots=True)
class HarnessResult:
    """外部 agent 干完一件活的收据。

    ``changed_files`` 是相对 ``TaskSpec.cwd`` 的路径元组，由适配器比对目录快照得出；
    ``usage`` 放 token/费用这类供应商口径的数字，缺就留空——不要编。
    ``reason`` 只在 ``ok=False`` 时有意义：``cancelled`` / ``timeout`` /
    ``failed`` / ``missing_cli``。
    """

    ok: bool
    changed_files: tuple[str, ...] = ()
    summary: str = ""
    usage: Mapping[str, Any] = field(default_factory=dict)
    raw_log_path: str = ""
    reason: str = ""


@runtime_checkable
class TaskHarness(Protocol):
    """外部 harness 适配器的唯一接口。

    实现只允许做三件事：起子进程、把事件流解析成 ``HarnessEvent``、取消与超时。
    提示词编排、工具实现、DB 访问都不在这里（红线 5）。
    """

    name: str

    async def run(
        self, spec: TaskSpec, on_event: Callable[[HarnessEvent], None] | None = None
    ) -> HarnessResult:
        """执行一份任务，返回收据；事件流逐行通过 ``on_event`` 交给调用方。"""
        ...
