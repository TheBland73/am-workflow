"""执行内核适配层：后端 NodeContext ⇄ 契约 NodeInvocation / NodeResult。

单独成模块是为了让 scheduling.py 只多一条「走哪条路」的分支：字段映射、状态比较、失败
折叠都在这里，legacy 那一支保持原样。契约包在函数体内导入，legacy 进程缺包也能 import。

P0-1 S2 起这一层是**双写**的：``to_node_result`` 把后端 result dict 搬进契约（契约不认识的
键原样进 ``payload``），``from_result`` 再搬回来，两个方向都不许丢字段——
``test_harness_wiring`` 的「同一结果两路逐字段相等」就是这条性质的回放。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict as dc_asdict
from dataclasses import fields as dc_fields
from typing import TYPE_CHECKING, Any

from app.engine import harness_bridge
from app.engine.runners import NodeContext, NodeFailureError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from am_contracts.harness import NodeInvocation, NodeResult

logger = logging.getLogger("am-workflow.harness")

#: 旧内核名。P0-1 起冻结，P1-3 随 ``runners/`` 一起删除。
LEGACY = "legacy"

#: 人工门归哪一侧。P0-1 的答案是「归后端」：人工节点在 ``scheduling`` 里就提前分流
#: （``role_catalog.is_human_node`` → 程序/模型/人工门），永远到不了内核，内核的
#: ``interrupt()/resume`` 在这条链上不会有人调。P1-2 把门做成事件协议的一部分时再翻真。
GATE_IN_KERNEL = False

_LEGACY_WARNED = False


#: 契约字段认识的键。其余键一律进 ``payload`` 原样透传——后端分叉数据比契约字段多得多。
_CONTRACT_KEYS = frozenset({"status", "summary", "tokens", "artifact", "artifact_version"})
_CONTEXT_FIELDS = frozenset(item.name for item in dc_fields(NodeContext))


class HarnessNodeFailureError(NodeFailureError):
    """内核 failed / cancelled 折成的后端失败：走既有 classify_failure 链路，另带 reason_code。"""

    def __init__(self, message: str, *, fatal: bool = False, reason_code: str | None = None,
                 payload: Mapping[str, Any] | None = None) -> None:
        super().__init__(message, fatal=fatal)
        self.reason_code = reason_code
        # 失败结果里的分叉数据也要能带出来，否则「搬运可逆」只对成功路径成立。
        self.payload: dict[str, Any] = dict(payload or {})


def harness_name() -> str:
    """当前进程的内核名（由 ``AM_KERNEL`` 决定，与 run 无关）。

    桥自己出错时按 legacy 报，只为日志不炸：真正的失败会在 ``execute`` 路径上抛出来，
    不会因为这里兜底就悄悄换成另一套调度。

    走到 ``legacy`` 说明有人显式设了 ``AM_KERNEL=legacy``：这条路已冻结（P1-3 删除），
    每个进程只喊一次，免得日志被逐节点刷屏。
    """
    global _LEGACY_WARNED
    try:
        name = harness_bridge.harness_name()
    except Exception:
        logger.debug("读执行内核名失败，按 legacy 上报", exc_info=True)
        return LEGACY
    if name == LEGACY and not _LEGACY_WARNED:
        _LEGACY_WARNED = True
        logger.warning("AM_KERNEL=legacy：正在走已冻结的旧内核路径（P1-3 随 runners/ 删除）")
    return name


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


def to_context(call: NodeInvocation) -> NodeContext:
    """NodeInvocation → NodeContext：按两张字段表的交集搬运，``extra`` 补 ``node_type`` 兜底键。

    用字段表而不是逐键手写：契约以后加字段，这里自动跟上，不会悄悄丢。
    """
    data = dc_asdict(call)
    extra = dict(data.pop("extra", {}) or {})
    extra.setdefault("node_type", str(data.get("type", "")))
    data["extra"] = extra
    return NodeContext(**{key: value for key, value in data.items() if key in _CONTEXT_FIELDS})


def to_node_result(result: Mapping[str, Any]) -> NodeResult:
    """后端 result dict → 契约 NodeResult：契约认识的进字段，其余原样进 ``payload``。

    ``artifact`` 只有在是字符串（kind）时才进 ``artifact_kind``；评审那类返回的是整条工件
    记录，压成字符串就丢了版本链，故留在 ``payload`` 里原样透传。
    """
    from am_contracts.harness import NodeResult, NodeStatus

    raw_status = result.get("status")
    try:
        status = NodeStatus(str(getattr(raw_status, "value", raw_status))) if raw_status else NodeStatus.DONE
    except ValueError:
        raise HarnessNodeFailureError(f"执行内核返回了未知状态：{raw_status!r}") from None
    artifact = result.get("artifact")
    kind = artifact if isinstance(artifact, str) and artifact else None
    version = result.get("artifact_version")
    version = int(version) if isinstance(version, int) else None
    # 只在真的搬进契约字段时才从 payload 里取掉；artifact 是整条记录（review 那种）时留在 payload。
    payload = {key: value for key, value in result.items()
               if key not in _CONTRACT_KEYS or (key == "artifact" and kind is None)
               or (key == "artifact_version" and version is None)}
    return NodeResult(
        status=status,
        summary=str(result.get("summary") or ""),
        artifact_kind=kind,
        artifact_version=version,
        tokens=int(result.get("tokens") or 0),
        payload=payload,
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
    payload = dict(result.payload or {})
    if status is NodeStatus.FAILED or status is NodeStatus.CANCELLED:
        # 取消不是偶发错误：fatal 跳过重试，直接进人工/终态分支。
        fatal = status is NodeStatus.CANCELLED
        raise HarnessNodeFailureError(message or "执行内核没有跑成功", fatal=fatal,
                                      reason_code=reason, payload=payload)
    # payload 先铺：它是后端原样的分叉数据（verdict/reroute/restore_to/artifact 记录…），
    # 契约字段只做兜底，同名时以 payload 为准，搬运才可逆。
    out: dict[str, Any] = payload
    out.setdefault("summary", result.summary or "")
    if result.tokens:
        # 0 与「没有计量」在消费侧等价（读取一律 ``or 0``），不写键才不会凭空多出来。
        out.setdefault("tokens", int(result.tokens))
    if result.artifact_kind and "artifact" not in out:
        out["artifact"] = result.artifact_kind
    if result.artifact_version is not None:
        out.setdefault("artifact_version", result.artifact_version)
    if status is NodeStatus.WAITING_HUMAN:
        out["suspended"] = True  # 内核停在门边：别顺手把节点标成 done
    return out


async def run_via_bridge(ctx: NodeContext) -> dict[str, Any]:
    """走桥跑一次节点；失败由 ``from_result`` 折成后端异常。

    取消要单独翻译：旧路径下节点抛 ``CancelledError`` 时 ``scheduling`` 会留一张「attempt
    未回执」的收据、把节点放回待调度，再让取消继续上抛（``_loop`` 收到后收摊，由
    ``recover()`` 接上）。LangGraph 会把节点内部的 ``CancelledError`` 包成自己的
    ``NodeCancelledError``（消息形如 ``Node 'step' raised asyncio.CancelledError``），
    那条分支就再也命中不了、还会被当成一次普通失败发 ``node_failed``。所以在这里翻回来：
    还原成 ``CancelledError``，调度侧的语义与旧内核逐字相同。
    """
    try:
        return from_result(await harness_bridge.execute(to_invocation(ctx)))
    except Exception as exc:
        if type(exc).__name__ == "NodeCancelledError":
            raise asyncio.CancelledError("运行被取消，attempt 未回执") from exc
        raise


async def decide_gate(run_id: str, *, gate_id: int, action: str, feedback: str | None = None,
                      target_node: str | None = None, edited_body: str | None = None,
                      artifact_kind: str | None = None) -> bool:
    """把人工门的裁决回放给内核；``GATE_IN_KERNEL`` 为假时一次都不碰桥（门归后端）。"""
    if not GATE_IN_KERNEL or harness_name() == LEGACY:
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
