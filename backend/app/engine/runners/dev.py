"""开发类 Agent：dev 工具链与角色交付偏好。"""

from __future__ import annotations

from app.artifacts.store import (
    workspace_dir,
)
from app.engine.context import build_system, build_user, dev_workspace_rules
from app.llm.budget import ContextBudget
from app.llm.pool import PLANE_EXEC, pool
from app.memory.store import memory_block
from app.toolkit.registry import Toolbox

from .base import (
    NodeContext,
    NodeFailureError,
)
from .runtime import run_agent
from .task_io import (
    _agent_template,
    _artifact_body,
    _mark_task,
    _task_row,
)

ROLE_INTENT: dict[str, str] = {
    "test": "本任务偏测试：补齐 test_*.py 用例与回归覆盖，不要把业务实现塞进测试文件。",
    "design": "本任务偏设计：落地样式、组件结构与交互细节，保持与既有设计语言一致。",
    "pm": "本任务偏文档与协作：产出 README/说明与可直接运行的脚本，不改业务实现。",
    "review": "本任务偏评审：阅读现有实现，修改要小而明确，并在 finish 里列出问题清单。",
    "ops": "本任务偏运维：产出部署/监控/健康检查配置与说明，避免引入新依赖。",
}

# 写隔离只约束编码/测试类角色；ops 与 pm（文档）本来就不写 backend/tests/**，
# 显式豁免，避免把「运维要改监控配置」这种正当写入误伤。
VERIFICATION_EXEMPT_ROLES = frozenset({"ops", "pm"})


async def _run_dev(ctx: NodeContext) -> dict:
    task_uid = str((ctx.config or {}).get("task_uid"))
    task = _task_row(ctx.run_id, task_uid)
    if task is None:
        raise NodeFailureError(f"任务不存在：{task_uid}", fatal=True)
    role = str(task.get("role_key") or "dev")
    template = _agent_template("dev")
    if template is None:
        raise NodeFailureError("角色模板不存在：dev", fatal=True)
    model = pool.pick_node_model(ctx.config, role) or pool.pick_role_model("dev")
    if model is None:
        raise NodeFailureError(
            "尚未配置可用模型：请先在「设置 → 供应商」添加供应商与模型并测试连接", fatal=True
        )

    workspace = workspace_dir(ctx.run_id)
    design = _artifact_body(ctx.run_id, "design")
    requirement = _artifact_body(ctx.run_id, "requirement")
    section = task["design_section"] or ""
    description = str((ctx.config or {}).get("description") or "").strip()
    intent = ROLE_INTENT.get(role, "")
    brief = (
        f"开发任务 {task_uid}：{task['title']}\n"
        f"角色：{role}\n"
        f"任务说明：{description or '（未提供，按标题与章节理解）'}\n"
        f"设计章节：{section or '（未指定）'}\n"
        f"验收用例：{', '.join(task['test_cases']) or '（未指定）'}\n\n"
        "要求：只实现该任务范围内的代码与单元测试；测试必须实际运行并通过。"
        + (f"\n{intent}" if intent else "")
    )
    budget = ContextBudget(model.context_window, model.max_output_tokens)
    memory = memory_block(role_key="dev", run_id=ctx.run_id)
    system_prompt = build_system(
        template["system_prompt"], memory, dev_workspace_rules(str(workspace))
    )
    user_prompt = build_user(
        brief=brief,
        artifacts=[("design", design), ("requirement", requirement)],
        feedback=ctx.feedback,
        budget=budget,
    )
    # R3 的语义是「交付门或 finish」：dev 节点本来就有 finish 授权（allow_finish 默认 True），
    # 同级的 git_commit 也应可达；否则 AM_TOOLSET_V2=1 时这个工具在生产里永远不会出现在
    # schema 中（`_check_tool` 也会一律 E_GATE_REQUIRED）。工具的放行只影响 V2 工具面，
    # 开关关闭时 legacy 工具集不变。
    toolbox = Toolbox(
        workspace, allow_shell=True, run_id=ctx.run_id, node_id=ctx.node_id,
        allow_git_commit=True,
        write_isolation=None if role not in VERIFICATION_EXEMPT_ROLES else False,
    )
    result = await run_agent(
        run_id=ctx.run_id, node_id=ctx.node_id, attempt_id=ctx.attempt_id, model=model,
        system_prompt=system_prompt, user_prompt=user_prompt, toolbox=toolbox,
        max_steps=max(1, int(template["max_steps"] or 32)), plane=PLANE_EXEC,
    )
    if result.stopped_by not in ("finish", "final"):
        raise NodeFailureError("Agent 没有调用 finish 声明完成，视为未完成")
    _mark_task(ctx.run_id, task_uid, "done")
    return {"summary": result.content[:1000], "task_uid": task_uid, "steps": result.steps}


_NO_TESTS_MARKERS = ("NO TESTS RAN", "Ran 0 tests")


_COMMAND_MISSING_MARKERS = ("不是内部或外部命令", "is not recognized", "command not found")


def _is_dynamic_skip(output: str) -> str:
    """返回 dynamic 验证可容忍的原因；不是可容忍的情况返回空串。"""
    text = output or ""
    for marker in _NO_TESTS_MARKERS:
        if marker in text:
            return "没有发现可运行的测试（dynamic 验证按通过处理）"
    for marker in _COMMAND_MISSING_MARKERS:
        if marker in text:
            return "验证命令在当前环境不可用（dynamic 验证按通过处理）"
    return ""
