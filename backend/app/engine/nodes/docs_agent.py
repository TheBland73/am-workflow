"""文档类 Agent：按角色产出文档产物。"""

from __future__ import annotations

from app.artifacts.store import (
    strip_outer_fence,
    write_artifact,
)
from app.db.base import session_scope
from app.db.models import Event
from app.engine.context import build_system, build_user, doc_output_rules
from app.engine.continuation import (
    MAX_CONTINUATIONS,
    continuation_messages,
    looks_truncated,
    stitch,
)
from app.engine.events import emit
from app.engine.validate import validate_artifact
from app.llm.budget import ContextBudget
from app.llm.pool import ProviderError, pool
from app.llm.types import Message
from app.memory.store import memory_block

from .base import (
    DEFAULT_INPUTS,
    NodeContext,
    NodeFailureError,
)
from .common import (
    _agent_template,
    _artifact_body,
    _input_artifacts,
)
from . import delivery as delivery_facts
from .runtime import run_agent


def _latest_verify_evidence(run_id: str) -> str:
    """交付节点的验证证据：events 表里最近一条 verify 节点的完成事件。

    verify 的执行结果（命令、退出码、输出）只活在事件流里，不在工件正文中；
    changelog 直接看输入工件只能写“未提供退出码”。这里把它捞成一条补充输入。
    查不到返回空串，由调用方决定不加——绝不塞空条目进上下文。
    """
    with session_scope() as s:
        rows = (
            s.query(Event)
            .filter(Event.run_id == run_id, Event.type == "node_finished")
            .order_by(Event.seq.desc())
            .limit(500)  # verify 紧邻 delivery，正常 run 不会积下 500 条完成事件
            .all()
        )
    for row in rows:
        payload = row.payload_json or {}
        node_key = str(payload.get("node_key") or "")
        summary = str(payload.get("summary") or "")
        if not (node_key.lower().startswith("verify") or "验证通过" in summary):
            continue
        # node_finished 本身就代表节点已成功结束；payload 若显式带状态则优先用它
        status = str(payload.get("status") or "done")
        ts = row.ts.isoformat() if row.ts else ""
        lines = [f"节点：{node_key or 'verify'}", f"状态：{status}"]
        if ts:
            lines.append(f"时间：{ts}")
        if summary:
            lines.append(f"摘要：{summary}")
        command = str(payload.get("command") or "")
        if command:
            lines.append(f"命令：{command}")
        output = str(payload.get("output") or "").strip()
        if output:
            # 退出码和 “Ran N tests / OK” 只在输出尾部，掐太狠等于没给证据
            lines.append(f"输出尾部：{output[-600:]}")
        return "\n".join(lines)
    return ""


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
    # changelog 的「成本摘要」（P1-4）由 _input_artifacts 内部按需注入：有就带上，没有就省略。
    # 这里保持两参数调用 —— 测试与补丁按 (run_id, kinds) 打桩，多一个关键字会破签名。
    artifacts = _input_artifacts(ctx.run_id, inputs)
    missing = [k for k in inputs if k not in {label for label, _ in artifacts}]
    if missing:
        await emit(ctx.run_id, "node_log", ctx.node_id,
                   {"level": "warn", "message": f"输入工件缺失：{', '.join(missing)}"})
    if kind == "changelog":
        # 交付文档要引用 verify 的执行结果，而它只在事件流里：补一条输入工件
        evidence = _latest_verify_evidence(ctx.run_id)
        if evidence:
            artifacts.append(("verify_result", evidence))
        # 交付事实（分支/HEAD/提交/构建/产物）由系统采集，模型只能引用不能编
        delivery_section, _facts = await delivery_facts.collect(ctx)
        artifacts.append(("delivery_facts", delivery_section))

    previous = _artifact_body(ctx.run_id, kind) if (ctx.config or {}).get("append") else ""
    # 任务工件的模块覆盖校验要对照设计正文：从输入工件里取，拿不到就按老行为跳过
    design_text = next((text for label, text in artifacts if label == "design"), None)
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
        max_steps=max(1, int(template["max_steps"] or 3)),
    )
    body = strip_outer_fence(result.content)

    def _cut_off(answer) -> bool:
        """这次输出是不是被长度上限截断（用量缺失时按「顶满上限」的启发式判不了，就不续写）。"""
        usage = getattr(answer, "usage", None)
        return looks_truncated(getattr(answer, "stop_reason", ""),
                               getattr(usage, "output_tokens", 0) or 0, budget.max_output)

    # 正文比单次输出上限长时供应商只会置 stop_reason=length：接着要，别把半篇当全文
    # 送校验（校验失败 → 重试同样失败 → 同因熔断，缺陷 run df1209a8dff3 的同族路径）。
    continuations = 0
    while continuations < MAX_CONTINUATIONS and _cut_off(result):
        continuations += 1
        try:
            extra = await run_agent(
                run_id=ctx.run_id, node_id=ctx.node_id, attempt_id=ctx.attempt_id, model=model,
                system_prompt=system_prompt, user_prompt="", toolbox=None, max_steps=1,
                extra_messages=[
                    Message(role="user", content=user_prompt),
                    *(Message(role=role, content=text)
                      for role, text in continuation_messages(body)),
                ])
        except ProviderError as exc:
            # 续写这段没打通：已写出的正文照样送校验（下面的告警会说明它可能不完整），
            # 不为了一段续写把整份文档判死、让人重跑一遍节点。
            await emit(ctx.run_id, "node_log", ctx.node_id, {
                "level": "warn",
                "message": f"文档续写第 {continuations} 段失败，保留已有正文：{exc}"[:300]})
            break
        if not extra.content.strip():
            break
        merged = stitch(body, strip_outer_fence(extra.content))
        if merged == body:
            # 一个字符都没接上（模型把上一段又写了一遍）：再问只会拿到同样的东西
            break
        body = merged
        result = extra
    if _cut_off(result):
        await emit(ctx.run_id, "node_log", ctx.node_id, {
            "level": "warn",
            "message": (f"{kind} 的输出被截断（finish_reason="
                        f"{getattr(result, 'stop_reason', '') or 'unknown'}，"
                        f"续写 {continuations} 次）；这份工件可能不完整，"
                        "请调大模型的最大输出后重试这一步")[:300]})
    if previous:
        body = previous.rstrip() + "\n\n---\n\n" + body
    if kind == "changelog":
        # 事实段追加在模型正文之后：模型漏写也不会丢，写错也盖不掉
        body = body.rstrip() + "\n\n" + delivery_section
    issues = validate_artifact(kind, body, design_text)
    if issues:
        raise NodeFailureError("工件校验未通过：" + "；".join(issues))
    record = write_artifact(
        ctx.run_id, kind, body, created_by=role, inputs=inputs, status="draft"
    )
    return {
        "summary": f"{kind} v{record['version']} 已生成（{len(body)} 字）",
        "artifact": record,
    }
