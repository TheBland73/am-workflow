"""verifier：独立验证（criteria=ac）。"""

from __future__ import annotations

import contextlib
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .evidence_io import _int_cfg, _tail

# ==================== 5. verifier：独立验证 ====================


async def verifier_handler(rc: RoleContext) -> RoleResult:
    """独立验证（criteria=ac）：不信执行者自述，自己把验证跑一遍。

    判定顺序：先跑 ``config.command``（自己跑出来的退出码才算数），再确认 ``config.script``
    指向的验证脚本确实在工作区里。两者都没有 = 没有验证手段 = 不通过。
    脚本只校验存在性，是否执行由 ``config.command`` 显式给出——避免"自动猜解释器"把
    环境差异算成被验证对象的错。
    """
    command = str(rc.cfg("command") or "").strip()
    script = str(rc.cfg("script") or "").strip()
    verified_tasks = list(dict.fromkeys(rc.task_uids("verify") + rc.task_uids("ac")))

    if not command and not script:
        return RoleResult(
            verdict="fail",
            summary="缺少 config.command 与 config.script：没有可复现的验证手段",
            evidences={"reproduced": {}, "exit_code": None},
            details={"reason": "no_verification_means", "verified_tasks": verified_tasks},
            blocking=1,
        )

    reproduced: dict[str, Any] = {}
    problems: list[str] = []
    exit_code: Any = None

    if command:
        timeout_s = _int_cfg(rc.cfg("timeout_s", 180), 180)
        outcome = await support.run_command(rc.run_id, command, timeout_s=timeout_s)
        exit_code = outcome.get("exit_code")
        output = str(outcome.get("output") or "")
        reproduced.update({
            "command": command,
            "timeout_s": timeout_s,
            "output_tail": _tail(output),
        })
        if exit_code != 0:
            problems.append(f"验证命令退出码 {exit_code}：{command}")

    if script:
        workspace = support.workspace(rc.run_id)
        workspace_resolved = workspace.resolve()
        try:
            target = (workspace / script).resolve()
        except OSError:
            target = workspace_resolved / "?"
        inside = workspace_resolved in target.parents or target == workspace_resolved
        exists = inside and target.is_file()
        reproduced.update({
            "script": script,
            "script_inside_workspace": inside,
            "script_exists": exists,
        })
        if exists:
            with contextlib.suppress(OSError):
                reproduced["script_bytes"] = target.stat().st_size
        if not inside:
            problems.append(f"验证脚本路径越界：{script}")
        elif not exists:
            problems.append(f"验证脚本不存在：{script}")

    details: dict[str, Any] = {
        "verified_tasks": verified_tasks,
        "problems": problems,
        "script_note": "只校验脚本存在；要真正执行请配置 config.command",
    }
    metrics: dict[str, float] = {"problems": float(len(problems))}
    if isinstance(exit_code, int):
        metrics["exit_code"] = float(exit_code)
    evidences = {"reproduced": reproduced, "exit_code": exit_code}

    if problems:
        return RoleResult(
            verdict="fail",
            summary=f"独立验证未通过：{problems[0]}",
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(problems),
        )

    summary = "独立验证通过："
    if command:
        summary += f"命令 {command}"
    if script:
        summary += f"{'；' if command else ''}脚本 {script} 就位"
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )
