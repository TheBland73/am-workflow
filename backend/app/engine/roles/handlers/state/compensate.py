"""补偿执行。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_failures import (
    COMPENSATE_OUTPUT_LIMIT,
    _fail,
    _notice,
)


async def compensate_handler(rc: RoleContext) -> RoleResult:
    """逐条执行外部副作用补偿动作；一条失败不中断，跑完按结果给结论。

    补偿计划来源两种：``cfg("actions")`` 直接给，或 ``cfg("plan_evidence")`` 指向的证据文件。
    同一 ``idempotency_key`` 只执行一次（计划被重放时不会把已撤销的动作再打一遍）。
    """
    plan = rc.cfg("actions")
    source = "config"
    if isinstance(plan, dict):
        plan = plan.get("actions") or []
    if not isinstance(plan, (list, tuple)) or not plan:
        evidence_name = str(rc.cfg("plan_evidence") or "")
        loaded = support.load_evidence(rc.run_id, evidence_name) if evidence_name else None
        if isinstance(loaded, dict):
            plan = loaded.get("actions") or []
            source = evidence_name
        elif isinstance(loaded, list):
            plan = loaded
            source = evidence_name
        else:
            plan = []
    items = [item for item in (plan or []) if item]
    if not items:
        if bool(rc.cfg("require_actions", True)):
            return _fail("没有补偿计划", details={"source": source, "require_actions": True})
        await _notice(rc, "info", "没有补偿计划，按配置跳过")
        return RoleResult(
            verdict="pass",
            summary="没有补偿计划，按配置免补偿",
            evidences={"executed": [], "failed": []},
            metrics={"executed_count": 0, "failed_count": 0},
            details={"source": source, "require_actions": False, "skipped": True},
        )

    timeout_s = int(rc.cfg("timeout_s", 120) or 120)
    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    deduped: list[str] = []
    seen_keys: set[str] = set()

    for entry in items:
        item = {"action": entry} if isinstance(entry, str) else entry
        if not isinstance(item, dict):
            failed.append({"action": str(item), "exit_code": None, "output": "补偿项格式非法"})
            continue
        action = str(item.get("action") or item.get("command") or "").strip()
        target = str(item.get("target") or "")
        key = str(item.get("idempotency_key") or item.get("key") or "").strip()
        if not action:
            failed.append({"action": "", "target": target, "idempotency_key": key,
                           "exit_code": None, "output": "补偿项缺少 action"})
            continue
        if key and key in seen_keys:
            deduped.append(key)
            continue
        if key:
            seen_keys.add(key)
        outcome = await support.run_command(rc.run_id, action, timeout_s=timeout_s)
        record = {
            "action": action,
            "target": target,
            "idempotency_key": key,
            "exit_code": outcome.get("exit_code"),
            "ok": bool(outcome.get("ok")) and not outcome.get("error"),
            "output": str(outcome.get("output") or "")[-COMPENSATE_OUTPUT_LIMIT:],
        }
        executed.append(record)
        if not record["ok"] or (record["exit_code"] not in (0, None)):
            failed.append(record)

    evidences = {
        "executed": executed,
        "failed": failed,
        "deduped_keys": deduped,
        "source": source,
    }
    metrics = {"executed_count": len(executed), "failed_count": len(failed)}
    details = {"source": source, "timeout_s": timeout_s, "deduped_keys": deduped}

    if failed:
        await _notice(rc, "error", f"补偿失败 {len(failed)} 项（共 {len(executed)} 项）",
                      failed=[item.get("action") for item in failed][:10])
        return RoleResult(
            verdict="fail",
            summary=f"补偿 {len(executed)} 项，失败 {len(failed)} 项；需人工确认外部系统实际状态",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(failed),
        )
    await _notice(rc, "info", f"补偿完成 {len(executed)} 项")
    return RoleResult(
        verdict="pass",
        summary=f"补偿完成：{len(executed)} 项全部成功",
        evidences=evidences, metrics=metrics, details=details,
    )
