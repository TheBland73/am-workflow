"""gate：命令门禁（criteria=exit_code）。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .evidence_io import _int_cfg, _log, _tail

# ==================== 1. gate：命令门禁 ====================


async def gate_handler(rc: RoleContext) -> RoleResult:
    """命令门禁（criteria=exit_code）：跑一条命令，只看退出码。

    退出码是唯一判据：输出再难看，退出码 0 就算过；输出再漂亮，退出码非 0 就是不过。
    没有配置命令不是"给个面子通过"，而是配置错误——直接不通过，让上游把命令补上。
    """
    command = str(rc.cfg("command") or "").strip()
    if not command:
        await _log(rc, "error", "命令门禁缺少 config.command，按不通过处理")
        return RoleResult(
            verdict="fail",
            summary="缺少 config.command",
            evidences={"command": "", "exit_code": None, "output_tail": ""},
            details={"reason": "missing_config", "config_key": "command"},
            blocking=1,
        )

    timeout_s = _int_cfg(rc.cfg("timeout_s", 180), 180)
    outcome = await support.run_command(rc.run_id, command, timeout_s=timeout_s)
    exit_code = outcome.get("exit_code")
    output = str(outcome.get("output") or "")
    passed = isinstance(exit_code, int) and exit_code == 0

    details: dict[str, Any] = {
        "timeout_s": timeout_s,
        "ok": passed,
        "output_excerpt": output[-500:],
    }
    verify_uids = rc.task_uids("verify")
    if verify_uids:
        # 挂了哪些验证任务，事后要能对上"这条命令替谁跑的"。
        details["verified_tasks"] = verify_uids
    if outcome.get("error"):
        details["error"] = str(outcome["error"])

    metrics: dict[str, float] = {"output_chars": float(len(output))}
    if isinstance(exit_code, int):
        metrics["exit_code"] = float(exit_code)

    evidences = {"command": command, "exit_code": exit_code, "output_tail": _tail(output)}

    if passed:
        return RoleResult(
            verdict="pass",
            summary=f"命令门禁通过：{command}",
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    summary = (
        f"命令未能执行：{command}"
        if exit_code is None
        else f"命令门禁失败：退出码 {exit_code}（{command}）"
    )
    await _log(rc, "error", summary, exit_code=exit_code)
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
        blocking=1,
    )
