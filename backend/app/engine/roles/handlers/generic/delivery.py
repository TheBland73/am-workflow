"""实现、集成与发布。"""

from __future__ import annotations

from typing import Any

from app.engine import runners as runners_mod
from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .decomposition import (
    _resolve_task_uid,
)
from .role_clone import (
    _SUCCESS_EXIT,
    _clone,
    _failure,
)


async def dev_handler(rc: RoleContext) -> RoleResult:
    """开发：按任务实现代码与测试，必须走完工具链才算完成。执行角色没有判定权。"""
    task_uid = _resolve_task_uid(rc)
    if not task_uid:
        return RoleResult(verdict="fail", summary="没有指定 task_uid，开发节点不知道该实现哪个任务",
                          blocking=1, details={"mounted": rc.task_uids()})
    node = _clone(rc, extra_config={"task_uid": task_uid}, assignee_role="dev")
    try:
        data = await runners_mod._run_dev(node)
    except runners_mod.NodeFailureError as exc:
        return _failure(exc, task_uid=task_uid)

    steps = int(data.get("steps") or 0)
    return RoleResult(
        verdict="pass",
        summary=str(data.get("summary") or "开发任务已执行")[:400],
        evidences={"files_changed": data.get("files") or [], "test_output": data.get("summary")},
        metrics={"steps": float(steps)},
        details={"task_uid": task_uid},
    )

async def specialist_handler(rc: RoleContext) -> RoleResult:
    """专才执行：与开发同一条链路，只是绑定不同的角色模板与领域提示。"""
    task_uid = _resolve_task_uid(rc)
    if not task_uid:
        return RoleResult(verdict="fail", summary="专才节点没有指定 task_uid", blocking=1)
    domain = str(rc.cfg("domain") or rc.cfg("role") or "dev")
    node = _clone(rc, extra_config={"task_uid": task_uid}, assignee_role=domain)
    try:
        data = await runners_mod._run_dev(node)
    except runners_mod.NodeFailureError as exc:
        return _failure(exc, task_uid=task_uid, domain=domain)

    return RoleResult(
        verdict="pass",
        summary=str(data.get("summary") or "专才任务已执行")[:400],
        evidences={"files_changed": data.get("files") or []},
        metrics={"steps": float(int(data.get("steps") or 0))},
        details={"task_uid": task_uid, "domain": domain},
    )

async def tool_call_handler(rc: RoleContext) -> RoleResult:
    """工具调用：确定的一步外部动作，按退出码定成败。"""
    command = str(rc.cfg("command") or "")
    if not command:
        return RoleResult(verdict="fail", summary="缺少 config.command", blocking=1)
    result = await support.run_command(
        rc.run_id, command, timeout_s=int(rc.cfg("timeout_s", 180) or 180),
        cwd=str(rc.cfg("cwd") or ""),
    )
    exit_code = result.get("exit_code")
    ok = result.get("ok") and exit_code == _SUCCESS_EXIT
    return RoleResult(
        verdict="pass" if ok else "fail",
        summary=(f"命令执行成功：{command}" if ok else f"命令失败（exit={exit_code}）：{command}"),
        evidences={"command": command, "exit_code": exit_code,
                   "output_tail": str(result.get("output") or "")[-1500:]},
        details={"ok": bool(ok), "error": result.get("error")},
        blocking=0 if ok else 1,
    )

async def integration_manager_handler(rc: RoleContext) -> RoleResult:
    """集成管理：找并行任务之间的语义冲突，给出合并顺序。只报不拦（执行角色无判定权）。"""
    rows = support.task_rows(rc.run_id)
    if not rows:
        return RoleResult(verdict="fail", summary="没有任务可供集成分析", blocking=1)

    by_section: dict[str, list[str]] = {}
    for row in rows:
        section = str(row.get("design_section") or "未指定")
        by_section.setdefault(section, []).append(str(row.get("task_uid")))

    conflicts: list[dict[str, Any]] = []
    for section, uids in by_section.items():
        if len(uids) < 2:
            continue
        waves = {str(r.get("wave")) for r in rows if str(r.get("task_uid")) in uids}
        if len(waves) == 1:  # 同一波次改同一章节 = 真并发冲突
            conflicts.append({"design_section": section, "tasks": uids,
                              "wave": sorted(waves)[0]})

    ordered = sorted(rows, key=lambda r: (int(r.get("wave") or 0), str(r.get("task_uid"))))
    merge_order = [str(r.get("task_uid")) for r in ordered]
    if conflicts:
        await rc.emit("node_log", {"level": "warn",
                                   "message": f"检出 {len(conflicts)} 处同波次同章节冲突，需仲裁"})
    return RoleResult(
        verdict="pass",
        summary=(f"检出 {len(conflicts)} 处并发冲突，已给出合并顺序" if conflicts
                 else "没有跨任务并发冲突"),
        evidences={"conflicts": conflicts, "merge_order": merge_order},
        metrics={"conflict_count": float(len(conflicts)), "task_count": float(len(rows))},
        details={"needs_arbiter": bool(conflicts)},
    )

async def deploy_handler(rc: RoleContext) -> RoleResult:
    """部署发布：没有回滚命令就不许执行（rules 判据）。"""
    command = str(rc.cfg("command") or "")
    rollback = str(rc.cfg("rollback_command") or "")
    if not command:
        return RoleResult(verdict="fail", summary="缺少 config.command", blocking=1)
    if not rollback:
        return RoleResult(verdict="fail", blocking=1,
                          summary="没有 rollback_command，不允许部署",
                          details={"env": rc.cfg("env")})

    result = await support.run_command(rc.run_id, command,
                                       timeout_s=int(rc.cfg("timeout_s", 300) or 300))
    exit_code = result.get("exit_code")
    ok = result.get("ok") and exit_code == _SUCCESS_EXIT
    return RoleResult(
        verdict="pass" if ok else "fail",
        summary=(f"已发布到 {rc.cfg('env', '目标环境')}" if ok
                 else f"发布失败（exit={exit_code}），需执行补偿"),
        evidences={"command": command, "exit_code": exit_code,
                   "rollback_command": rollback,
                   "output_tail": str(result.get("output") or "")[-1500:]},
        details={"compensate": rollback if not ok else None, "env": rc.cfg("env")},
        blocking=0 if ok else 1,
    )
