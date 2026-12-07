"""开发类 Agent：dev 工具链与角色交付偏好。"""

from __future__ import annotations

from app.artifacts.store import (
    workspace_dir,
)
from app.engine import checkpoint
from app.extras import workspace_git
from app.engine.context import build_system, build_user, dev_workspace_rules
from app.engine.doc_read import task_note
from app.llm.budget import ContextBudget
from app.llm.pool import pool
from app.memory.store import memory_block
from app.toolkit.registry import Toolbox

from .base import (
    NodeContext,
    NodeFailureError,
)
from .common import (
    _agent_template,
    _artifact_body,
    _mark_task,
    _task_row,
)
from .runtime import run_agent

ROLE_INTENT: dict[str, str] = {
    "test": "本任务偏测试：补齐 test_*.py 用例与回归覆盖，不要把业务实现塞进测试文件。",
    "design": "本任务偏设计：落地样式、组件结构与交互细节，保持与既有设计语言一致。",
    "pm": "本任务偏文档与协作：产出 README/说明与可直接运行的脚本，不改业务实现。",
    "review": "本任务偏评审：阅读现有实现，修改要小而明确，并在 finish 里列出问题清单。",
    "ops": "本任务偏运维：产出部署/监控/健康检查配置与说明，避免引入新依赖。",
}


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
    # P1-1：工作区先 git 化并切到本运行的分支，再让 Agent 动手。
    # 分支与 sha 记进 runs.config_json（复用现有 JSON 列），产物从此有可回溯的提交。
    workspace_git.ensure_repo(workspace)
    run_git = workspace_git.ensure_run_branch(workspace, ctx.run_id)
    workspace_git.record_run_git(ctx.run_id, branch=run_git["branch"], sha=run_git["sha"])
    # P0-5：节点开始前记下工作区摘要，重启后拿它判「能不能复用上次结果」。
    checkpoint.begin(ctx)
    design = _artifact_body(ctx.run_id, "design")
    requirement = _artifact_body(ctx.run_id, "requirement")
    section = task["design_section"] or ""
    description = str((ctx.config or {}).get("description") or "").strip()
    # 规划期把交付物写在任务行下面的缩进正文里（tasks 表没有这一列），
    # 不读它就只剩标题 + 章节号，Agent 只能靠勘察猜该写什么。
    deliverable = task_note(ctx.run_id, task_uid)
    intent = ROLE_INTENT.get(role, "")
    if deliverable and deliverable.strip() == description:
        deliverable = ""
    brief = (
        f"开发任务 {task_uid}：{task['title']}\n"
        f"角色：{role}\n"
        f"任务说明：{description or '（未提供，按标题与章节理解）'}\n"
        + (f"交付清单：\n{deliverable}\n" if deliverable else "")
        + f"设计章节：{section or '（未指定）'}\n"
        f"验收用例：{', '.join(task['test_cases']) or '（未指定）'}\n\n"
        "要求：只实现该任务范围内的代码与单元测试；测试必须实际运行并通过。\n"
        "执行纪律：勘察不超过 3 步（read_file / list_files），第 4 步之前必须开始 write_file；"
        "每写完一个文件立即落盘，不要把读取全攒在前面；测试通过后立刻调用 finish 总结。"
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
    toolbox = Toolbox(workspace, allow_shell=True)
    result = await run_agent(
        run_id=ctx.run_id, node_id=ctx.node_id, attempt_id=ctx.attempt_id, model=model,
        system_prompt=system_prompt, user_prompt=user_prompt, toolbox=toolbox,
        max_steps=max(1, int(template["max_steps"] or 32)),
    )
    if result.stopped_by != "finish":
        raise NodeFailureError(
            f"Agent 在第 {result.steps} 步以 {result.stopped_by} 结束，"
            "未调用 finish 声明完成，视为未完成"
        )
    _mark_task(ctx.run_id, task_uid, "done")
    # P0-5/P1-1：先落结束摘要，再把这次节点的产出提交成一条 git 记录。
    state = checkpoint.finish(ctx)
    head = workspace_git.commit_node(workspace, node_key=ctx.node_key, attempt_no=ctx.attempt_no)
    return {
        "summary": result.content[:1000],
        "task_uid": task_uid,
        "steps": result.steps,
        # 结果里的这些键会原样进 node_finished 事件：前端/排查能从事件上直接看到产物落点。
        "git_branch": run_git["branch"],
        "git_sha": head,
        "workspace_digest": state["end_digest"],
        "workspace_changed": state["changed"],
    }


# 只有「命令本身在当前环境跑不起来」才算环境性跳过。
# 注意：没跑出测试（"Ran 0 tests" / "NO TESTS RAN"）是**失败**，不是跳过 —— 一个用例都没执行、
# 或压根没有入口文件却发合格证，正是「三个库文件也能判定验证通过」事故的根因。
_COMMAND_MISSING_MARKERS = ("不是内部或外部命令", "is not recognized", "command not found")


def _is_dynamic_skip(output: str) -> str:
    """返回 dynamic 验证可容忍的原因；不是可容忍的情况返回空串。

    判定已收窄为「验证命令在当前环境不可用」这一类环境缺失；
    零测试输出不再视作跳过，调用方按失败处理（见 verify.py 的入口/冒烟校验）。
    """
    text = output or ""
    for marker in _COMMAND_MISSING_MARKERS:
        if marker in text:
            return "验证命令在当前环境不可用（dynamic 验证按通过处理）"
    return ""
