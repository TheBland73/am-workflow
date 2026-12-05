"""入口出口：想法采集、需求、设计规格"""

from __future__ import annotations

from ..spec import RoleSpec, TaskSlot
from .slots import SLOT_TRACE

ENTRANCE_SPECS: tuple[RoleSpec, ...] = (
    # ==================== 入口出口 ====================
    RoleSpec(
        role_key="start",
        name="Start",
        family="entrance",
        node_type="core.pass",
        kind="control",
        mount_policy="forbidden",
        stage="entrance",
        description="接收外部请求（想法、工单、反馈），并明确本次运行的输入到底是什么。",
        when="每次运行有且只有一个起始节点；不要拿它做业务。",
        logic="不做任何决策：只记录 run.created 事件与输入指纹。输入缺失则拒绝启动。",
        legacy_types=("START",),
    ),
    RoleSpec(
        role_key="intake",
        name="Intake",
        family="entrance",
        node_type="agent.task",
        kind="exec",
        criteria="schema",
        delegates="prompt",
        task_slots=(TaskSlot("clarify", "澄清问题", "把想法变成可评审变更请求所必须先定下来的点。",
                             multiple=True, role_keys=("intake", "pm")),),
        mount_policy="advisory",
        evidence=("change_request",),
        stage="entrance",
        description="把一句话的想法整理成结构化的变更请求（背景、目标、非目标、约束、成功标准）。",
        when="想法进入工作流后的第一步，早于任何讨论轮次。",
        logic="输出必须是合法 JSON（缺字段即判失败）；不碰技术选型，那属于方案环节。",
        config_fields=("artifact", "role"),
        legacy_types=("INTAKE",),
    ),
    RoleSpec(
        role_key="spec_integrity_guard",
        name="Spec Integrity Guard",
        family="entrance",
        node_type="gate.spec_integrity",
        kind="exec",
        criteria="trace",
        task_slots=(SLOT_TRACE,),
        mount_policy="strict",
        task_scope="run",
        evidence=("spec_fingerprint", "broken_links", "declared_sections"),
        stage="entrance",
        description="开工前确认规格自洽：需求条目有验收标准、设计分节能对上需求、任务能对上分节；断链即阻断启动。",
        when="任务编排之前，以及人工改过规格之后。",
        logic=(
            "断链按类计数，每类都算阻断项："
            "(1) 需求没有验收标准；(2) 设计分节引用了不存在的需求；"
            "(3) 任务引用了不存在的分节。"
            "任一阻断项即判不通过，不留给上游自动修。"
        ),
        config_fields=("require_ac", "require_design_link", "require_task_link"),
        legacy_types=("SPEC_INTEGRITY_GUARD",),
    ),
    RoleSpec(
        role_key="end",
        name="End",
        family="entrance",
        node_type="core.pass",
        kind="control",
        mount_policy="forbidden",
        stage="entrance",
        description="收口本次运行：确认没有悬着的阻断项，并写入运行的终态。",
        when="每次运行有且只有一个出口节点。",
        logic="还有节点未完成或门禁未裁决即判失败；否则标记运行结束。",
        legacy_types=("END",),
    ),
)
