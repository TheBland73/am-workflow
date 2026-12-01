"""人工节点：人工门与人工代理"""

from __future__ import annotations

from ..spec import RoleSpec

HUMAN_SPECS: tuple[RoleSpec, ...] = (
    # ==================== 人工 ====================
    RoleSpec(
        role_key="human_gate",
        name="Human Approval",
        family="human",
        node_type="gate.human",
        kind="wait",
        criteria="manual",
        delegates="manual",
        mount_policy="advisory",
        evidence=("decision", "decided_by", "feedback"),
        blocking=True,
        human=True,
        stage="",
        description="由人拍板的位置：通过、驳回，或带着反馈重跑。它不占执行槽。",
        when="结论带主观成分，或代价高到需要有人签字时。",
        logic="只有人能改状态；系统负责把证据（改动、验证输出、风险）铺全，人只做判断。",
        config_fields=("title", "description", "policy"),
        legacy_types=("HUMAN_GATE",),
    ),
    RoleSpec(
        role_key="human_proxy",
        name="Human Proxy",
        family="human",
        node_type="gate.human",
        kind="wait",
        criteria="manual",
        delegates="manual",
        mount_policy="forbidden",
        evidence=("delegated_to", "decision"),
        human=True,
        stage="",
        description="人不在时按事先写好的规则代为裁决，且只用于低风险门禁。",
        when="L1 低风险变更，且代理规则已被明确授权。",
        logic="代理只套用既有规则、绝不改规则；代理作出的裁决会标注为代裁，事后可以推翻。",
        config_fields=("rules", "delegated_to"),
    ),
)
