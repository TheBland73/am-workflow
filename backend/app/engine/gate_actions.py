"""门动作矩阵：12 个决策动作 + 8 个控制动作（S13 · 02 C2）。

唯一性判据：每个动作声明 ``(是否决策动作, 后置门状态, 后置节点状态, epoch 增量)``。
决策动作只落到既有 Node 状态（pending/running/ready/done/failed/skipped/waiting_human），
门状态仍只用 open / approved / rejected —— 动作语义靠 ``decision_json.action`` 区分。

本模块是纯常量 + 查询，不写库、不发事件；执行落在 ``engine/gates.py``（决策动作）
与 ``api/runs/control.py``（控制动作）。
"""

from __future__ import annotations

from dataclasses import dataclass

# 门状态值域：S13 明确不扩（waive / accept_risk 一律落 approved）。
GATE_STATUSES = ("open", "approved", "rejected")

# 节点状态值域（Run 七态之外的单节点状态沿用既有集合，不新增）。
NODE_STATUSES = ("pending", "running", "ready", "done", "failed", "skipped", "waiting_human")


@dataclass(frozen=True)
class ActionSpec:
    """一个决策/控制动作的声明。"""

    action: str
    scope: str                      # "decision" | "control"
    gate_status: str | None         # 后置门状态；None = 不变
    node_status: str | None         # 后置门节点状态；None = 不变
    epoch_delta: int = 0
    requires_feedback: bool = False
    requires_target: bool = False
    requires_artifact_body: bool = False
    description: str = ""


def _decision(action: str, gate_status: str | None, node_status: str | None,
              *, epoch_delta: int = 0, feedback: bool = False, target: bool = False,
              artifact_body: bool = False, description: str = "") -> ActionSpec:
    return ActionSpec(action=action, scope="decision", gate_status=gate_status,
                      node_status=node_status, epoch_delta=epoch_delta,
                      requires_feedback=feedback, requires_target=target,
                      requires_artifact_body=artifact_body, description=description)


def _control(action: str, description: str) -> ActionSpec:
    return ActionSpec(action=action, scope="control", gate_status=None,
                      node_status=None, description=description)


# 12 个决策动作（02 §3.2 表）。顺序即前端默认展示顺序。
DECISION_ACTIONS: dict[str, ActionSpec] = {
    spec.action: spec for spec in (
        _decision("approve", "approved", "done", description="通过，工件置 approved"),
        _decision("edit_and_approve", "approved", "done", artifact_body=True,
                  description="先写工件新版本再通过"),
        _decision("reject", "rejected", "pending", feedback=True, target=True,
                  description="驳回并把目标与下游重置 pending"),
        _decision("delegate", "approved", "pending", description="交给后台判定"),
        _decision("waive", "approved", "skipped", description="豁免：记 waived，不伪装成 done"),
        _decision("accept_risk", "approved", "done", description="接受风险，分数不追认"),
        _decision("request_evidence", "rejected", "pending",
                  description="要求补充命令、退出码与回执"),
        _decision("retry_node", "approved", "pending", description="只重试本节点，不重置下游"),
        _decision("rewind_checkpoint", "rejected", "pending", epoch_delta=1, target=True,
                  description="回到检查点：目标闭包重置 pending，epoch +1"),
        _decision("escalate", None, None, description="升级给更上一级，门保持 open"),
        _decision("abort", "rejected", None, description="中止运行，run 置 failed"),
        _decision("noop_ack", None, None, description="已阅留痕，门保持 open"),
    )
}

# 8 个控制动作（02 §3.2 表）：run / 调度层，不进决策账本的状态迁移，但同表留痕。
CONTROL_ACTIONS: dict[str, ActionSpec] = {
    spec.action: spec for spec in (
        _control("pause", "暂停运行"),
        _control("resume", "继续运行"),
        _control("stop", "停止运行"),
        _control("nudge", "立即触发一次调度 tick"),
        _control("reopen_gate", "误点撤销：新开一扇门，旧门保持已处理"),
        _control("force_retry", "只重置 attempts 计数，不动图"),
        _control("set_gate_mode", "auto / model / human 三档门模式"),
        _control("export_evidence", "导出门 + 决策 + 回执 JSON 包"),
    )
}


def decision_names() -> tuple[str, ...]:
    return tuple(DECISION_ACTIONS)


def control_names() -> tuple[str, ...]:
    return tuple(CONTROL_ACTIONS)


def spec_for(action: str) -> ActionSpec | None:
    return DECISION_ACTIONS.get(action) or CONTROL_ACTIONS.get(action)


def requested_actions_for(*, gate_kind: str | None, node_config: dict | None) -> list[str]:
    """一扇门可点的动作白名单（前端按它渲染，未适配的动作不返回）。

    - 会议内确认点（gate.kind 非空）：通过 / 驳回 / 交给后台；
    - 失败转人工门（config.escalation）：通过 / 豁免 / 重试本节点 / 升级 / 中止 / 已阅；
    - 工件门：通过 / 编辑后通过 / 驳回 / 要证据 / 回检查点 / 升级 / 中止 / 已阅；
      VERIFY / REVIEW 严格门额外允许 accept_risk。
    """
    config = dict(node_config or {})
    if gate_kind == "budget_extension":
        # 预算扩展门：通过 = 追加额度后重试本节点；拒绝/中止 = 收口这次运行。
        return ["approve", "reject", "abort"]
    if gate_kind:
        return ["approve", "reject", "delegate"]
    if config.get("escalation"):
        return ["approve", "waive", "retry_node", "escalate", "abort", "noop_ack"]
    actions = ["approve", "edit_and_approve", "reject", "request_evidence",
               "rewind_checkpoint", "escalate", "abort", "noop_ack"]
    if str(config.get("check") or "") in ("verify", "review"):
        actions.insert(-1, "accept_risk")
    return actions
