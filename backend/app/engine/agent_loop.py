"""Agent 循环：流式输出 → 工具调用 → 观测 → 再推理（设计规格 §5.2）。"""
from __future__ import annotations

import json
from dataclasses import dataclass

from app.config import settings
from app.conversation.compact import CompactionStats, make_summarizer, maybe_compact, summary_of
from app.conversation.policy import DEFAULT_POLICY, policy_for_run
from app.conversation.store import record_compaction
from app.db.base import session_scope
from app.db.models import Message as MessageRow
from app.engine.events import emit, emit_token
from app.engine.params import output_cap_for
from app.engine.usage import BudgetExceededError, add_attempt_usage, consume_run_budget
from app.llm.budget import ContextBudget
from app.llm.pool import ModelInfo, pool
from app.llm.types import GenParams, Message, Usage
from app.toolkit.registry import Toolbox, ToolOutcome

_COMPACT_COOLDOWN_STEPS = 3      # 压完仍在触发线之上时，隔几步再试，不每一步都重压

#: 只读工具：连续调它们而不落盘，说明 Agent 在"反复勘察"而不是在干活。
_READ_ONLY_TOOLS = frozenset({"read_file", "list_files"})
#: 步数太少的角色（评审 2 步、交付 3 步）不加提醒，那是正常的两三步活。
_NUDGE_MIN_STEPS = 6
#: 连续只读的提醒上限：提醒是补救，不是每步唠叨；超过它会污染前缀并挤占上下文。
_MAX_STREAK_NUDGES = 3


class AgentExceededError(RuntimeError):
    pass


# 旧名保留：`tests/` 与第三方调用点仍在用；下个版本删
AgentExceeded = AgentExceededError


@dataclass
class AgentResult:
    content: str
    usage: Usage
    steps: int
    stopped_by: str
    # 供应商给出的停止原因（stop / length / max_tokens ...）。上层据此判断「被截断」：
    # 只看 usage 顶满额度会在网关不回报用量时失明，会议发言也就不会续写。
    stop_reason: str = ""


def _save_message(node_id: int, attempt_id: int, role: str, content: str,
                  tool_calls: list | None = None, tool_call_id: str | None = None) -> None:
    with session_scope() as s:
        s.add(
            MessageRow(
                node_id=node_id,
                attempt_id=attempt_id,
                role=role,
                content_json={
                    "content": content,
                    "tool_calls": tool_calls or [],
                    "tool_call_id": tool_call_id,
                },
            )
        )


def _brief(value, limit: int = 600) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "…"


def _maybe_nudge(messages: list[Message], *, step: int, max_steps: int,
                 readonly_streak: int, nudges: dict[str, int]) -> tuple[int, dict[str, int]]:
    """请求模型前补一句行为提醒：步数将尽、或连续只读不写。

    ``readonly_streak`` 由工具循环维护（写文件/跑命令清零，只读累加）。提醒只在原生
    工具协议的主循环里插：会议用 ``extra_messages`` 自带消息列表，往里加人会打乱
    冻结区的缓存前缀，那边由调用方自己管。
    """
    remaining = max_steps - step
    streak_limit = max(4, max_steps // 4)
    if remaining <= 1 and nudges["budget"] < 2:
        messages.append(Message(role="user", content=(
            f"预算提醒：这是第 {step}/{max_steps} 步，只剩 {max(remaining, 0)} 步。"
            "停止勘察，把当前进展 write_file 落盘并调用 finish；"
            "没有 finish 本轮会被判为未完成，已经做的修改也会被下一次重试覆盖。"
        )))
        nudges["budget"] += 1
    elif remaining == 2 and nudges["budget"] == 0:
        messages.append(Message(role="user", content=(
            f"预算提醒：只剩 {remaining} 步。先用 write_file 把文件落盘，"
            "再用一步跑测试，最后调用 finish。"
        )))
        nudges["budget"] += 1
    if readonly_streak >= streak_limit and nudges["streak"] < _MAX_STREAK_NUDGES:
        messages.append(Message(role="user", content=(
            f"行为提醒：你已经连续 {readonly_streak} 次只读操作（read_file / list_files），"
            "一个文件都没有写。任务文档已给出交付清单；请立刻用 write_file 写出第一个文件，"
            "再用 run_command 跑测试，最后 finish。继续读取不会推进任务，步数会耗尽。"
        )))
        nudges["streak"] += 1
        readonly_streak = 0
    return readonly_streak, nudges


async def _call_stream(model: ModelInfo, messages: list[Message], schemas: list[dict] | None,
                       params: GenParams, *, run_id: str, node_id: int,
                       token_extra: dict | None = None) -> tuple[Message, Usage]:
    adapter = pool.adapter_for(model)
    provider = model.provider
    assert provider is not None
    sem = await pool.slot(provider)
    usage = Usage()
    message: Message | None = None
    async with sem:
        async for event in adapter.stream(messages, schemas, params):
            if event.kind == "text_delta":
                if settings.stream_tokens:
                    emit_token(run_id, node_id, event.text, token_extra)
            elif event.kind == "usage" and event.usage:
                usage = event.usage
            elif event.kind == "done":
                message = event.message
                if event.usage and event.usage.total:
                    usage = event.usage
    if message is None:
        raise AgentExceededError("模型流意外结束，未收到完整回复")
    return message, usage


async def run_agent(*, run_id: str, node_id: int, attempt_id: int, model: ModelInfo,
                    system_prompt: str, user_prompt: str, toolbox: Toolbox | None,
                    max_steps: int = 12, temperature: float = 0.4, quiet: bool = False,
                    token_extra: dict | None = None,
                    extra_messages: list[Message] | None = None) -> AgentResult:
    # 单次输出上限读模型配置（含 params 里的 max_output_tokens 覆盖）：老模型兜底 4096，
    # deepseek 系列默认 32768，上界按上下文窗口收窄。越界值不截断，回落到兜底并留一条 warn。
    output_cap, cap_error = output_cap_for(model)
    if cap_error and not quiet:
        await emit(run_id, "node_log", node_id,
                   {"level": "warn",
                    "message": f"模型的输出上限配置不生效（按 {output_cap} 兜底）：{cap_error}"[:300]})
    if toolbox is not None and not model.cap_tools:
        return await _run_json_protocol(
            run_id=run_id, node_id=node_id, attempt_id=attempt_id, model=model,
            system_prompt=system_prompt, user_prompt=user_prompt, toolbox=toolbox,
            max_steps=max_steps, temperature=temperature, output_cap=output_cap,
        )

    schemas = toolbox.schemas() if toolbox else None
    messages = [Message(role="system", content=system_prompt)]
    messages += extra_messages if extra_messages is not None else [
        Message(role="user", content=user_prompt)]
    total = Usage()
    cooldown_until = 0
    readonly_streak = 0
    nudges = {"budget": 0, "streak": 0}
    # 最后一条 assistant 消息的停止原因：message 在循环里会被后续消息覆盖，
    # 单独留一份才能让 final 那个返回点稳定带出「是被截断还是真写完了」。
    stop_reason = ""
    for step in range(1, max_steps + 1):
        # 输入预算按模型配置算（上下文窗口 + 配置的输出上限），不在这里写死任何数字
        budget = ContextBudget(model.context_window, output_cap)
        params = GenParams(
            model=model.model_name,
            temperature=temperature,
            # 15% 的输出预留只是兜底：配好 32768 时不能被窗口比例的 15% 凭空压回去
            max_tokens=max(output_cap, budget.max_output),
        )
        if extra_messages is None and len(messages) > 2 and step >= cooldown_until:
            # 压缩钩子：占用不到阈值时原样返回（此时不会留下任何记录）。
            # 调用方给了现成的消息列表（会议）时跳过：冻结区由调用方自己管理，这里压了会破坏前缀。
            # 摘要失败时按原消息继续——压缩只是优化，不该让已经跑了很久的节点作废、从头重来。
            # 预算耗尽是例外：那是要由人处理的事，照常上抛。
            try:
                policy = policy_for_run(run_id)
            except Exception:
                policy = DEFAULT_POLICY       # 读策略失败按默认策略压，压缩辅助步骤不杀死节点
            input_budget = budget.input_budget
            stats = CompactionStats()

            async def report_progress(index: int, total: int | None) -> None:
                done = f"/{total}" if total else ""
                await emit(run_id, "node_log", node_id, {
                    "level": "info", "message": f"压缩上下文：第 {index}{done} 块"})

            try:
                compacted, before_tokens, after_tokens = await maybe_compact(
                    run_id=run_id, node_id=node_id, model=model, policy=policy,
                    messages=messages, stats=stats, on_progress=report_progress,
                    summarize=make_summarizer(run_id=run_id, attempt_id=attempt_id, model=model))
            except BudgetExceededError:
                raise
            except Exception as exc:
                compacted, before_tokens, after_tokens = messages, -1, -1
                # 摘要失败也进入冷却：供应商对这类请求持续失败时，不必每一步都再试一次
                cooldown_until = step + _COMPACT_COOLDOWN_STEPS
                await emit(run_id, "node_log", node_id, {
                    "level": "warn",
                    "message": f"上下文压缩失败，按原内容继续：{exc}"[:300]})
            if compacted is not messages:
                try:
                    await record_compaction(
                        run_id=run_id, node_id=node_id, attempt_id=attempt_id,
                        scope="agent_loop", summary=summary_of(compacted) or "",
                        before_tokens=before_tokens, after_tokens=after_tokens,
                        calls=stats.calls, summarized_tokens=stats.summarized_tokens)
                except Exception as exc:
                    # 留痕失败不该让已经压好的内容丢失：照常换用压缩后的视图
                    await emit(run_id, "node_log", node_id, {
                        "level": "warn",
                        "message": f"压缩留痕失败（照常使用压缩后的内容）：{exc}"[:300]})
                messages = compacted
                if after_tokens >= policy.compact_at * max(1, input_budget):
                    # 压不到触发线以下：冷却几轮再试，避免每一步都把最近的消息重新摘要一遍
                    cooldown_until = step + _COMPACT_COOLDOWN_STEPS
        if extra_messages is None and max_steps >= _NUDGE_MIN_STEPS:
            # 压缩之后再插提醒：先压能省 token，插在压缩前会被下一次摘要吃掉。
            readonly_streak, nudges = _maybe_nudge(
                messages, step=step, max_steps=max_steps,
                readonly_streak=readonly_streak, nudges=nudges)
        if not quiet:
            await emit(run_id, "node_log", node_id,
                       {"level": "info",
                        "message": f"第 {step}/{max_steps} 步：请求模型 {model.display_name}"})
        message, usage = await _call_stream(model, messages, schemas, params,
                                            run_id=run_id, node_id=node_id,
                                            token_extra=token_extra)
        stop_reason = message.stop_reason or ""
        total.input_tokens += usage.input_tokens
        total.output_tokens += usage.output_tokens
        total.cached_tokens += usage.cached_tokens
        add_attempt_usage(attempt_id, usage, model_id=model.id)
        consume_run_budget(run_id, usage)
        if usage.total and not quiet:
            await emit(run_id, "node_log", node_id,
                       {"level": "debug",
                        "message": "tokens in/out = "
                                  f"{usage.input_tokens}/{usage.output_tokens}"})
        _save_message(node_id, attempt_id, "assistant", message.content,
                      [{"id": c.id, "name": c.name, "args": c.args} for c in message.tool_calls])
        messages.append(message)

        if not message.tool_calls:
            return AgentResult(content=message.content, usage=total, steps=step,
                               stopped_by="final", stop_reason=stop_reason)

        for call in message.tool_calls:
            await emit(run_id, "node_tool_call", node_id,
                       {"tool": call.name, "args": _brief(call.args)})
            if call.name == "write_file":
                readonly_streak = 0
            elif call.name in _READ_ONLY_TOOLS:
                readonly_streak += 1
            else:
                readonly_streak = 0     # run_command 等也算行动，别把"跑测试"当空转
            outcome = await toolbox.execute(call.name, call.args) if toolbox else ToolOutcome(
                "无可用工具", True
            )
            await emit(run_id, "node_tool_result", node_id,
                       {"tool": call.name, "output": _brief(outcome.output, 1500),
                        "is_error": outcome.is_error})
            tool_message = Message(role="tool", content=outcome.output,
                                   tool_call_id=call.id, name=call.name)
            messages.append(tool_message)
            _save_message(node_id, attempt_id, "tool", outcome.output, tool_call_id=call.id)
            if outcome.finished:
                summary = outcome.output
                return AgentResult(content=summary, usage=total, steps=step,
                                   stopped_by="finish")
    raise AgentExceededError(f"超过最大步数 {max_steps}，Agent 未声明完成")


async def _run_json_protocol(*, run_id: str, node_id: int, attempt_id: int, model: ModelInfo,
                             system_prompt: str, user_prompt: str, toolbox: Toolbox,
                             max_steps: int, temperature: float,
                             output_cap: int) -> AgentResult:
    """无原生工具能力时的降级：提示词 JSON 协议（模型接入配置设计 §6）。"""
    protocol = (
        "\n\n你没有原生工具调用能力。每轮必须只输出一个 JSON 对象，不要输出解释或 Markdown：\n"
        '{"tool": "<工具名>", "args": {...}}\n'
        '或 {"final": "<最终答案/总结>"}\n'
        f"可用工具：{', '.join(t['name'] for t in toolbox.schemas())}"
    )
    messages = [
        Message(role="system", content=system_prompt + protocol),
        Message(role="user", content=user_prompt),
    ]
    adapter = pool.adapter_for(model)
    total = Usage()
    for step in range(1, max_steps + 1):
        params = GenParams(model=model.model_name, temperature=temperature,
                           max_tokens=output_cap)
        if max_steps > 1 and step >= max_steps:
            # JSON 协议每轮都能插一条 user 消息，代价比原生协议低，最后一步直接点名收尾。
            messages.append(Message(role="user", content=(
                '这是最后一步：必须直接输出 {"final": "<总结>"}，不要再调用工具。')))
        reply = await adapter.chat(messages, None, params)
        stop_reason = reply.stop_reason or ""
        step_usage = Usage(
            input_tokens=adapter.count_tokens_estimate(messages),
            output_tokens=max(1, len(reply.content) // 3),
        )
        total.input_tokens += step_usage.input_tokens
        total.output_tokens += step_usage.output_tokens
        add_attempt_usage(attempt_id, step_usage, model_id=model.id)
        consume_run_budget(run_id, step_usage)
        _save_message(node_id, attempt_id, "assistant", reply.content)
        messages.append(reply)
        data = _extract_json(reply.content)
        if data is None:
            messages.append(Message(role="user", content="格式错误：请只输出一个合法 JSON 对象。"))
            continue
        if "final" in data:
            return AgentResult(content=str(data["final"]), usage=total, steps=step,
                               stopped_by="final", stop_reason=stop_reason)
        name = str(data.get("tool") or "")
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        outcome = await toolbox.execute(name, args)
        messages.append(
            Message(role="user", content=f"工具 {name} 的结果：\n{outcome.output}")
        )
        if outcome.finished:
            return AgentResult(content=outcome.output, usage=total, steps=step,
                               stopped_by="finish")
    raise AgentExceededError(f"超过最大步数 {max_steps}（JSON 协议）")


def _extract_json(text: str) -> dict | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        return None
