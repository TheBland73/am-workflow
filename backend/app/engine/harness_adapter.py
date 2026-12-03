"""执行内核适配层：后端 NodeContext ⇄ 契约 NodeInvocation / NodeResult。

单独成模块是为了让 scheduling.py 只多一条「走哪条路」的分支：字段映射、状态比较、失败
折叠都在这里，legacy 那一支保持原样。契约包在函数体内导入，legacy 进程缺包也能 import。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.engine import harness_bridge
from app.engine.runners import NodeContext, NodeFailureError

if TYPE_CHECKING:
    from am_contracts.harness import NodeInvocation, NodeResult

logger = logging.getLogger("am-workflow.harness")

#: 注册表回落的实现名。
LEGACY = "legacy"


class HarnessNodeFailureError(NodeFailureError):
    """内核 failed / cancelled 折成的后端失败：走既有 classify_failure 链路，另带 reason_code。"""

    def __init__(self, message: str, *, fatal: bool = False, reason_code: str | None = None) -> None:
        super().__init__(message, fatal=fatal)
        self.reason_code = reason_code


def harness_name(run_id: str) -> str:
    """当前 run 选中的内核名；桥自己出错时按 legacy 处理（灰度只许失败到老路径）。"""
    try:
        return harness_bridge.harness_name_for_run(run_id)
    except Exception:
        logger.debug("harness_name_for_run(%s) 失败，按 legacy 处理", run_id, exc_info=True)
        return LEGACY


def to_invocation(ctx: NodeContext) -> NodeInvocation:
    """NodeContext → NodeInvocation：同名同义直传，ctx 装不下的（node_type 等）进 extra。"""
    from am_contracts.harness import NodeInvocation

    extra = dict(ctx.extra or {})
    extra.setdefault("node_type", ctx.type)  # 后端内部叫法，内核按 type 判分支时兜底
    return NodeInvocation(
        run_id=ctx.run_id, node_id=ctx.node_id, node_key=ctx.node_key, type=ctx.type,
        type_key=ctx.type_key, name=ctx.name, phase=ctx.phase, attempt_id=ctx.attempt_id,
        attempt_no=ctx.attempt_no, feedback=ctx.feedback, idea=ctx.idea,
        config=dict(ctx.config or {}), assignee=dict(ctx.assignee or {}), extra=extra,
    )


def from_result(result: NodeResult) -> dict[str, Any]:
    """NodeResult → 后端 result dict；failed / cancelled 折成 HarnessNodeFailureError。"""
    from am_contracts.harness import NodeStatus

    try:
        status = NodeStatus(getattr(result.status, "value", result.status))
    except ValueError:
        raise HarnessNodeFailureError(f"执行内核返回了未知状态：{result.status!r}") from None
    message = str(result.error or result.summary or "").strip()
    code = getattr(result, "reason_code", None)
    reason = None if code is None else str(getattr(code, "value", code))
    if status is NodeStatus.FAILED or status is NodeStatus.CANCELLED:
        # 取消不是偶发错误：fatal 跳过重试，直接进人工/终态分支。
        fatal = status is NodeStatus.CANCELLED
        raise HarnessNodeFailureError(message or "执行内核没有跑成功", fatal=fatal,
                                      reason_code=reason)
    out: dict[str, Any] = {"summary": result.summary or "", "tokens": int(result.tokens or 0)}
    if result.artifact_kind:
        out["artifact"] = result.artifact_kind
    if result.artifact_version is not None:
        out["artifact_version"] = result.artifact_version
    if status is NodeStatus.WAITING_HUMAN:
        out["suspended"] = True  # 内核停在门边：别顺手把节点标成 done
    return out


async def run_via_bridge(ctx: NodeContext) -> dict[str, Any]:
    """走桥跑一次节点；失败由 from_result 折成后端异常。"""
    return from_result(await harness_bridge.execute(to_invocation(ctx)))


async def decide_gate(run_id: str, *, gate_id: int, action: str, feedback: str | None = None,
                      target_node: str | None = None, edited_body: str | None = None,
                      artifact_kind: str | None = None) -> bool:
    """把人工门的裁决回放给内核；legacy 或桥出错都只返回 False，不影响 legacy 响应。"""
    if harness_name(run_id) == LEGACY:
        return False
    try:
        from am_contracts.harness import GateDecision

        decision = GateDecision(gate_id=gate_id, action=action, feedback=feedback,
                                target_node=target_node, edited_body=edited_body,
                                artifact_kind=artifact_kind)
        await harness_bridge.resume(run_id, decision)
    except Exception:
        logger.warning("回放门的决定给执行内核失败（run=%s gate=%s）", run_id, gate_id, exc_info=True)
        return False
    return True


def forget(run_id: str) -> None:
    """终态清理：丢掉按 run 缓存的实例。"""
    try:
        harness_bridge.forget(run_id)
    except Exception:
        logger.warning("清理执行内核缓存失败（run=%s）", run_id, exc_info=True)
