"""角色运行时：把节点交给对应角色的处理器，并把结论、证据、失败语义收口。

调用链：

``orchestrator._run_attempt`` → ``runners.execute_node`` → ``node_types.dispatch``
→（executor == "role"）→ ``roles.runtime.run`` → ``handlers.<family>.<role>``

运行时的四件事，顺序不能变：

1. **解析角色**（谁在这里）与**校验挂载**（它挂的任务对不对）——配置错误当场失败；
2. **执行处理器**——处理器只产出 ``RoleResult``，不改工件、不改节点状态；
3. **落证据**——结论、指标、槽位、未通过项一律写进 ``evidence/``，供人工门与复盘读取；
4. **翻译失败语义**——不是所有"不通过"都等于"报错"：
   - ``fail`` / ``block``：抛 ``NodeFailureError``（非 fatal），交给编排器重试→升级人工；
   - 节点类型是 ``REVIEW`` 且 ``block``：返回结果字典，走评审回流（指定返工任务）；
   - ``wait``：返回字典，由编排器之外的等待机制接住（人工门/定时）。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from app.engine.roles import mounts, support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]


def handler_map() -> dict[str, Handler]:
    """惰性导入，避免 roles.runtime ↔ runners 的循环依赖。"""
    from app.engine.roles.handlers import REGISTRY

    return REGISTRY


def get_handler(role_key: str) -> Handler:
    handler = handler_map().get(role_key)
    if handler is None:
        raise RoleError(
            f"角色 {role_key} 还没有处理器",
            role_key=role_key,
            hint="在 app/engine/roles/handlers 下补齐，并登记到 REGISTRY",
        )
    return handler


def _slot_summary(rc: RoleContext) -> dict[str, int]:
    return {key: len(rows) for key, rows in rc.slots.items()}


def _evidence_payload(rc: RoleContext, result: RoleResult) -> dict[str, Any]:
    return {
        "role": rc.spec.role_key,
        "role_name": rc.spec.name,
        "family": rc.spec.family,
        "criteria": rc.spec.criteria,
        "delegates": rc.spec.delegates,
        "node_key": rc.node_key,
        "attempt": rc.attempt_no,
        "created_at": support.now_iso(),
        "verdict": result.verdict,
        "summary": result.summary,
        "route": result.route,
        "restore_to": result.restore_to,
        "blocking": result.blocking,
        "targets": result.targets,
        "evidence": result.evidences,
        "metrics": result.metrics,
        "details": result.details,
        "slots": _slot_summary(rc),
        "mount_issues": rc.mount_issues,
        "tasks": [str(t.get("task_uid")) for t in rc.tasks],
        "fingerprints": support.artifact_versions(rc.run_id),
    }


def persist_evidence(rc: RoleContext, result: RoleResult) -> str:
    payload = _evidence_payload(rc, result)
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    name = f"{rc.spec.role_key}-{rc.node_key}-a{rc.attempt_no}"
    support.save_evidence(rc.run_id, name, payload)
    support.save_evidence(rc.run_id, f"{rc.spec.role_key}-{rc.node_key}", payload)
    # 证据指纹让人工门能确认"人看到的就是这次跑出来的"，而不是上一轮的残留。
    import hashlib

    return hashlib.sha256(payload_json.encode("utf-8")).hexdigest()[:16]


def _failure_message(rc: RoleContext, result: RoleResult) -> str:
    message = result.summary or f"{rc.spec.name} 未通过"
    if result.blocking:
        message = f"{message}（{result.blocking} 个阻塞项）"
    if result.targets:
        message = f"{message}；返工目标：{', '.join(result.targets[:8])}"
    return message


async def run(ctx: Any) -> dict:
    """执行一个角色节点的完整流程。签名与 ``runners.execute_node`` 一致。"""
    from app.engine.runners import NodeFailureError

    try:
        spec = mounts.resolve_role(ctx)
    except RoleError as exc:
        raise NodeFailureError(
            f"{exc.message}{('；' + exc.hint) if exc.hint else ''}", fatal=True
        ) from exc

    rc = mounts.build_context(ctx, spec)

    try:
        mounts.enforce(spec, rc.mount_issues)
    except RoleError as exc:
        await rc.emit("node_log", {
            "level": "error",
            "message": f"角色 {spec.name} 挂载校验失败：{exc.message}",
            "mount_issues": rc.mount_issues,
        })
        raise NodeFailureError(
            f"{exc.message}{('；' + exc.hint) if exc.hint else ''}", fatal=True
        ) from exc

    if rc.mount_issues:
        await rc.emit("node_log", {
            "level": "warn",
            "message": f"角色 {spec.name} 有 {len(rc.mount_issues)} 条挂载提示",
            "mount_issues": rc.mount_issues,
        })

    if spec.human:
        # 人工角色由编排器按角色声明（human=true）在跑执行器之前拦下。
        # 走到这里说明编排器没认这个角色，不能假装通过。
        raise NodeFailureError(
            f"人工节点 {rc.node_key}（{spec.name}）应由编排器等待人的决定，不应进入执行器",
            fatal=True,
        )

    handler = get_handler(spec.role_key)
    try:
        result = await handler(rc)
    except RoleError as exc:
        raise NodeFailureError(
            f"{exc.message}{('；' + exc.hint) if exc.hint else ''}",
            fatal=exc.fatal,
        ) from exc
    if not isinstance(result, RoleResult):  # 防御：处理器必须返回 RoleResult
        raise NodeFailureError(f"角色 {spec.role_key} 的处理器返回了非法结果", fatal=True)

    if not result.evidences and rc.issued:
        result.evidences = dict(rc.issued)
    if not result.metrics and rc.metrics:
        result.metrics = dict(rc.metrics)

    fingerprint = persist_evidence(rc, result)
    await rc.emit("node_log", {
        "level": "info" if result.verdict in ("pass", "skip") else "warn",
        "message": f"{spec.name}：{result.summary or result.verdict}",
        "role": spec.role_key,
        "verdict": result.verdict,
        "evidence_fingerprint": fingerprint,
        "blocking": result.blocking,
    })

    payload = result.to_dict()
    payload["role"] = spec.role_key
    payload["evidence_fingerprint"] = fingerprint

    if result.verdict == "block":
        # block 的含义是「知道退给谁」：把 targets 交给编排器定位节点并重跑，
        # 编排器定位不到会转人工，而不是在这里变成一次无意义的重试。
        return payload
    if result.verdict == "rework":
        # 返工不等于失败：目标重跑，判据节点自己按轮次计数。
        return payload
    if result.verdict == "wait":
        # 等待（汇合未齐 / 定时未到）走可重试失败：退避后再判，超次数转人工。
        raise NodeFailureError(f"暂未就绪，稍后重判：{result.summary or rc.spec.name}", fatal=False)
    if result.verdict == "fail":
        raise NodeFailureError(_failure_message(rc, result), fatal=False)
    return payload
