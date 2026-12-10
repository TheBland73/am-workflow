"""文档类 Agent：按角色产出文档产物。"""

from __future__ import annotations

from app.artifacts.store import (
    strip_outer_fence,
    write_artifact,
)
from app.engine.context import build_system, build_user, doc_output_rules
from app.engine.events import emit
from app.engine.validate import validate_artifact
from app.llm.budget import ContextBudget
from app.llm.pool import PLANE_EXEC, pool
from app.memory.store import memory_block

from .base import (
    DEFAULT_INPUTS,
    NodeContext,
    NodeFailureError,
)
from .delivery import publish_if_configured
from .runtime import run_agent
from .task_io import (
    _agent_template,
    _artifact_body,
    _input_artifacts,
)


async def _run_doc_agent(ctx: NodeContext) -> dict:
    role = (ctx.assignee or {}).get("role")
    if not role:
        raise NodeFailureError("AGENT 节点缺少 assignee.role", fatal=True)
    template = _agent_template(role)
    if template is None:
        raise NodeFailureError(f"角色模板不存在：{role}", fatal=True)
    model = pool.pick_node_model(ctx.config, role)
    if model is None:
        raise NodeFailureError(
            "尚未配置可用模型：请先在「设置 → 供应商」添加供应商与模型并测试连接", fatal=True
        )

    kind = (ctx.config or {}).get("artifact")
    if not kind:
        raise NodeFailureError("AGENT 节点缺少 config.artifact", fatal=True)
    inputs = list((ctx.config or {}).get("inputs") or DEFAULT_INPUTS.get(kind, []))
    artifacts = _input_artifacts(ctx.run_id, inputs)
    missing = [k for k in inputs if k not in {label for label, _ in artifacts}]
    if missing:
        await emit(ctx.run_id, "node_log", ctx.node_id,
                   {"level": "warn", "message": f"输入工件缺失：{', '.join(missing)}"})

    previous = _artifact_body(ctx.run_id, kind) if (ctx.config or {}).get("append") else ""
    memory = memory_block(role_key=role, run_id=ctx.run_id)
    budget = ContextBudget(model.context_window, model.max_output_tokens)
    system_prompt = build_system(template["system_prompt"], memory, doc_output_rules(kind))
    instruction = (ctx.config or {}).get("instruction") or f"完成「{ctx.name}」节点的工作。"
    revised: tuple[str, str] | None = None
    if ctx.feedback and not (ctx.config or {}).get("append"):
        # 带着反馈重跑是修订，不是重写：把上一版完整交给模型，让它逐条处理反馈
        last_version = _artifact_body(ctx.run_id, kind)
        if last_version:
            revised = (f"{kind}（上一版）", last_version)
            instruction += (
                "\n这是一次修订：在上一版的基础上逐条处理反馈，不重写反馈没有涉及的内容；"
                "每处修改的下面用一行“修改说明：”写明对应哪条意见。")
    try:
        user_prompt = build_user(
            brief=instruction, artifacts=artifacts, feedback=ctx.feedback, budget=budget,
            previous=revised,
        )
    except ValueError as exc:
        raise NodeFailureError(str(exc), fatal=True) from exc
    result = await run_agent(
        run_id=ctx.run_id, node_id=ctx.node_id, attempt_id=ctx.attempt_id, model=model,
        system_prompt=system_prompt, user_prompt=user_prompt, toolbox=None,
        max_steps=max(1, int(template["max_steps"] or 3)), plane=PLANE_EXEC,
    )
    body = strip_outer_fence(result.content)
    if previous:
        body = previous.rstrip() + "\n\n---\n\n" + body
    if kind == "changelog":
        # 交付是 changelog 的一部分：先推分支/开 PR/发 release，把证据贴进正文再落盘
        body, _delivered = await publish_if_configured(ctx, body)
    issues = validate_artifact(kind, body)
    if issues:
        raise NodeFailureError("工件校验未通过：" + "；".join(issues))
    record = write_artifact(
        ctx.run_id, kind, body, created_by=role, inputs=inputs, status="draft"
    )
    return {
        "summary": f"{kind} v{record['version']} 已生成（{len(body)} 字）",
        "artifact": record,
    }
