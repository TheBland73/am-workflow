"""Agent 循环：流式输出 → 工具调用 → 观测 → 再推理（设计规格 §5.2）。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.config import settings
from app.conversation.compact import CompactionStats, make_summarizer, maybe_compact, summary_of
from app.conversation.policy import DEFAULT_POLICY, policy_for_run
from app.conversation.store import record_compaction
from app.db.base import session_scope
from app.db.models import Message as MessageRow
from app.db.models.runs import journal_transition
from app.engine.events import emit, emit_token
from app.engine.usage import BudgetExceededError, add_attempt_usage, consume_run_budget
from app.llm.budget import ContextBudget
from app.llm.pool import ModelInfo, pool
from app.llm.types import GenParams, Message, Usage
from app.toolkit.registry import Toolbox, ToolOutcome

_COMPACT_COOLDOWN_STEPS = 3      # 压完仍在触发线之上时，隔几步再试，不每一步都重压
log = logging.getLogger("am-workflow.agent_loop")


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


def _item_key(step: int, kind: str, tool_call_id: str | None, content: str) -> str:
    """确定性条目键：同一步骤的同一次工具调用必然落到同一个键上。"""
    tail = tool_call_id or hashlib.sha1((content or "").encode("utf-8")).hexdigest()[:8]
    return f"{max(0, int(step))}:{kind}:{tail}"


def _kind_for(role: str, tool_calls: list | None) -> str:
    if role == "tool":
        return "tool_result"
    if role == "assistant":
        return "assistant_tool_calls" if tool_calls else "assistant_text"
    return role if role in ("system", "user") else "assistant_text"


def _save_message(node_id: int, attempt_id: int, role: str, content: str,
                  tool_calls: list | None = None, tool_call_id: str | None = None,
                  *, step: int = 0, kind: str | None = None,
                  name: str | None = None) -> None:
    """落一条消息。journal 开关打开时额外写 item_key / kind / seq 并按键去重。

    默认关时保持旧语义：新列走库默认值（item_key 为空），不产生额外查询。
    """
    content_json = {
        "content": content,
        "tool_calls": tool_calls or [],
        "tool_call_id": tool_call_id,
    }
    if settings.journal_v2 and name is not None:
        content_json["name"] = name
    if not settings.journal_v2:
        with session_scope() as s:
            s.add(MessageRow(node_id=node_id, attempt_id=attempt_id, role=role,
                             content_json=content_json))
        return
    resolved = kind or _kind_for(role, tool_calls)
    item_key = _item_key(step, resolved, tool_call_id, content)
    # 落库即「running -> ok」：写入点也过迁移矩阵，避免绕过 JOURNAL_TRANSITIONS。
    status = journal_transition("running", "ok")
    with session_scope() as s:
        last = (
            s.query(func.max(MessageRow.seq))
            .filter(MessageRow.attempt_id == attempt_id)
            .scalar() or 0
        )
        s.execute(
            sqlite_insert(MessageRow)
            .values(
                node_id=node_id, attempt_id=attempt_id, role=role,
                content_json=content_json, item_key=item_key, kind=resolved,
                status=status, seq=int(last) + 1,
            )
            .on_conflict_do_nothing()
        )


def _load_resume(node_id: int, attempt_id: int):
    """读续跑上下文；开关关、没有可续跑条目或读失败时返回 None（按全新开始）。"""
    if not (settings.journal_v2 and settings.resume_from_journal):
        return None
    try:
        from app.engine.orchestrator.resume import load_resume_context

        return load_resume_context(node_id, attempt_id)
    except Exception as exc:       # 续跑是优化，读 journal 失败不该让节点作废
        log.warning("读取 journal 续跑上下文失败（按全新开始）：%s", exc)
        return None


def _resume_notice(resume) -> str:
    return (f"从第 {resume.resumed_from_step} 步续跑：前 {len(resume.messages)} 条记录"
            "已从 journal 重放；已完成的步骤不要重做。")


async def _complete_pending_batch(*, run_id: str, node_id: int, attempt_id: int,
                                  pending, toolbox: Toolbox | None,
                                  messages: list[Message]) -> AgentResult | None:
    """补完中断的工具调用批：已 ``ok`` 的结果直接复用，只执行缺结果的调用。

    工具调用按条目幂等：中断在批次中间时不再把整步交给模型重做，已完成的写/执行
    副作用不会再次发生。返回 AgentResult 表示这一批里带了 finish 声明。
    """
    _save_message(node_id, attempt_id, "assistant", pending.message.content,
                  [{"id": call.id, "name": call.name, "args": call.args}
                   for call in pending.message.tool_calls], step=pending.step)
    messages.append(pending.message)
    for call in pending.message.tool_calls:
        recorded = pending.results.get(call.id)
        if recorded is not None:
            messages.append(recorded)
            _save_message(node_id, attempt_id, "tool", recorded.content,
                          tool_call_id=call.id, step=pending.step,
                          name=recorded.name or call.name)
            if (recorded.name or call.name) == "finish":
                _save_message(node_id, attempt_id, "assistant", recorded.content,
                              step=pending.step, kind="finish")
                return AgentResult(content=recorded.content, usage=Usage(),
                                   steps=pending.step, stopped_by="finish")
            continue
        await emit(run_id, "node_tool_call", node_id,
                   {"tool": call.name, "args": _brief(call.args)})
        outcome = await toolbox.execute(call.name, call.args) if toolbox else ToolOutcome(
            "无可用工具", True)
        await emit(run_id, "node_tool_result", node_id,
                   {"tool": call.name, "output": _brief(outcome.output, 1500),
                    "is_error": outcome.is_error})
        messages.append(Message(role="tool", content=outcome.output,
                                tool_call_id=call.id, name=call.name))
        _save_message(node_id, attempt_id, "tool", outcome.output,
                      tool_call_id=call.id, step=pending.step, name=call.name)
        if outcome.finished:
            _save_message(node_id, attempt_id, "assistant", outcome.output,
                          step=pending.step, kind="finish")
            return AgentResult(content=outcome.output, usage=Usage(),
                               steps=pending.step, stopped_by="finish")
    return None


def _brief(value, limit: int = 600) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "…"


async def _call_stream(model: ModelInfo, messages: list[Message], schemas: list[dict] | None,
                       params: GenParams, *, run_id: str, node_id: int,
                       token_extra: dict | None = None,
                       plane: str | None = None) -> tuple[Message, Usage]:
    adapter = pool.adapter_for(model, plane=plane)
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
                    extra_messages: list[Message] | None = None,
                    json_mode: bool = False,
                    plane: str | None = None) -> AgentResult:
    if toolbox is not None and not model.cap_tools:
        return await _run_json_protocol(
            run_id=run_id, node_id=node_id, attempt_id=attempt_id, model=model,
            system_prompt=system_prompt, user_prompt=user_prompt, toolbox=toolbox,
            max_steps=max_steps, temperature=temperature, plane=plane,
        )

    schemas = toolbox.schemas() if toolbox else None
    # 会议调用方给了现成消息列表（冻结区由它管理），不掺 journal 重放。
    resume = _load_resume(node_id, attempt_id) if extra_messages is None else None
    messages = [Message(role="system", content=system_prompt)]
    if extra_messages is not None:
        messages += extra_messages
    else:
        messages.append(Message(role="user", content=user_prompt))
        if resume is not None:
            messages += resume.messages
            if resume.pending is not None:
                completed = await _complete_pending_batch(
                    run_id=run_id, node_id=node_id, attempt_id=attempt_id,
                    pending=resume.pending, toolbox=toolbox, messages=messages)
                if completed is not None:
                    return completed
            notice = _resume_notice(resume)
            messages.append(Message(role="user", content=notice))
            _save_message(node_id, attempt_id, "user", notice,
                          step=resume.next_step, kind="retry_notice")
    start_step = resume.next_step if resume is not None else 1
    total = Usage()
    cooldown_until = 0
    for step in range(start_step, max_steps + 1):
        budget = ContextBudget(model.context_window, model.max_output_tokens)
        params = GenParams(
            model=model.model_name,
            temperature=temperature,
            # 单次输出上限跟模型配置走：模型的输出上限与窗口 15% 取小，输入预算已为它留位
            max_tokens=budget.max_output,
            # 结构化调用要求供应商直接产出 JSON 对象；不支持 JSON 模式的模型照常走提示词
            json_mode=bool(json_mode and getattr(model, "cap_json", True)),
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
        if step == max_steps:
            # 最后一步的硬提醒：模型常在调试里耗尽步数、始终不调 finish，
            # 导致整个节点作废。这里明确要求它收尾。
            messages.append(Message(role="user", content=(
                f"这是最后一步（{step}/{max_steps}）。立即调用 finish 工具给出完成总结；"
                "不要再调用其他工具或继续调试。")))
        if not quiet:
            await emit(run_id, "node_log", node_id,
                       {"level": "info",
                        "message": f"第 {step}/{max_steps} 步：请求模型 {model.display_name}"})
        message, usage = await _call_stream(model, messages, schemas, params,
                                            run_id=run_id, node_id=node_id,
                                            token_extra=token_extra, plane=plane)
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
                      [{"id": c.id, "name": c.name, "args": c.args} for c in message.tool_calls],
                      step=step)
        messages.append(message)

        if not message.tool_calls:
            if settings.journal_v2:
                _save_message(node_id, attempt_id, "assistant", message.content,
                              step=step, kind="finish")
            return AgentResult(content=message.content, usage=total, steps=step,
                               stopped_by="final")

        for call in message.tool_calls:
            await emit(run_id, "node_tool_call", node_id,
                       {"tool": call.name, "args": _brief(call.args)})
            outcome = await toolbox.execute(call.name, call.args) if toolbox else ToolOutcome(
                "无可用工具", True
            )
            await emit(run_id, "node_tool_result", node_id,
                       {"tool": call.name, "output": _brief(outcome.output, 1500),
                        "is_error": outcome.is_error})
            tool_message = Message(role="tool", content=outcome.output,
                                   tool_call_id=call.id, name=call.name)
            messages.append(tool_message)
            _save_message(node_id, attempt_id, "tool", outcome.output,
                          tool_call_id=call.id, step=step, name=call.name)
            if outcome.finished:
                summary = outcome.output
                if settings.journal_v2:
                    _save_message(node_id, attempt_id, "assistant", summary,
                                  step=step, kind="finish")
                return AgentResult(content=summary, usage=total, steps=step,
                                   stopped_by="finish")
    # 步数耗尽：不再作废整个节点，强制收尾一次（关闭工具），把已有工作作为总结返回。
    # 目的：模型在多轮调试里常见「写完了但不调用 finish」，让它整节点失败再重试既烧钱
    # 又可能永远复现。收尾总结仍会进入任务记录，验证/评审照常兜底质量。
    wrap_budget = ContextBudget(model.context_window, model.max_output_tokens)
    wrap_params = GenParams(model=model.model_name, temperature=temperature,
                            max_tokens=wrap_budget.max_output)
    wrap_messages = [
        *messages,
        Message(role="user", content=(
            f"已达到最大步数 {max_steps}。请直接用文字输出本次完成情况总结"
            "（改了什么、测试结果、遗留问题），不要再调用工具。")),
    ]
    try:
        final, usage = await _call_stream(model, wrap_messages, None, wrap_params,
                                          run_id=run_id, node_id=node_id,
                                          token_extra=token_extra, plane=plane)
    except BudgetExceededError:
        raise
    except Exception:
        raise AgentExceededError(f"超过最大步数 {max_steps}，Agent 未声明完成") from None
    total.input_tokens += usage.input_tokens
    total.output_tokens += usage.output_tokens
    total.cached_tokens += usage.cached_tokens
    add_attempt_usage(attempt_id, usage, model_id=model.id)
    consume_run_budget(run_id, usage)
    await emit(run_id, "node_log", node_id, {
        "level": "warn",
        "message": f"达到最大步数 {max_steps}，已强制收尾并记录总结"})
    if settings.journal_v2:
        _save_message(node_id, attempt_id, "assistant", final.content,
                      step=max_steps + 1, kind="finish")
    return AgentResult(content=final.content, usage=total, steps=max_steps + 1,
                       stopped_by="finish")


async def _run_json_protocol(*, run_id: str, node_id: int, attempt_id: int, model: ModelInfo,
                             system_prompt: str, user_prompt: str, toolbox: Toolbox,
                             max_steps: int, temperature: float,
                             plane: str | None = None) -> AgentResult:
    """无原生工具能力时的降级：提示词 JSON 协议（模型接入配置设计 §6）。"""
    protocol = (
        "\n\n你没有原生工具调用能力。每轮必须只输出一个 JSON 对象，不要输出解释或 Markdown：\n"
        '{"tool": "<工具名>", "args": {...}}\n'
        '或 {"final": "<最终答案/总结>"}\n'
        f"可用工具：{', '.join(t['name'] for t in toolbox.schemas())}"
    )
    resume = _load_resume(node_id, attempt_id)
    messages = [
        Message(role="system", content=system_prompt + protocol),
        Message(role="user", content=user_prompt),
    ]
    if resume is not None:
        messages += resume.messages
        notice = _resume_notice(resume)
        messages.append(Message(role="user", content=notice))
        _save_message(node_id, attempt_id, "user", notice,
                      step=resume.next_step, kind="retry_notice")
    start_step = resume.next_step if resume is not None else 1
    adapter = pool.adapter_for(model, plane=plane)
    total = Usage()
    for step in range(start_step, max_steps + 1):
        params = GenParams(model=model.model_name, temperature=temperature,
                           max_tokens=min(4096, model.max_output_tokens or 4096))
        reply = await adapter.chat(messages, None, params)
        step_usage = Usage(
            input_tokens=adapter.count_tokens_estimate(messages),
            output_tokens=max(1, len(reply.content) // 3),
        )
        total.input_tokens += step_usage.input_tokens
        total.output_tokens += step_usage.output_tokens
        add_attempt_usage(attempt_id, step_usage, model_id=model.id)
        consume_run_budget(run_id, step_usage)
        _save_message(node_id, attempt_id, "assistant", reply.content, step=step)
        messages.append(reply)
        data = _extract_json(reply.content)
        if data is None:
            messages.append(Message(role="user", content="格式错误：请只输出一个合法 JSON 对象。"))
            continue
        if "final" in data:
            if settings.journal_v2:
                _save_message(node_id, attempt_id, "assistant", str(data["final"]),
                              step=step, kind="finish")
            return AgentResult(content=str(data["final"]), usage=total, steps=step,
                               stopped_by="final")
        name = str(data.get("tool") or "")
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        outcome = await toolbox.execute(name, args)
        messages.append(
            Message(role="user", content=f"工具 {name} 的结果：\n{outcome.output}")
        )
        if outcome.finished:
            if settings.journal_v2:
                _save_message(node_id, attempt_id, "assistant", outcome.output,
                              step=step, kind="finish")
            return AgentResult(content=outcome.output, usage=total, steps=step,
                               stopped_by="finish")
    raise AgentExceededError(f"超过最大步数 {max_steps}（JSON 协议）")


def _json_candidates(text: str):
    """依次给出可能是一个 JSON 值的片段：整段、围栏块、每个配平的 {...}。"""
    stripped = text.strip()
    if stripped:
        yield stripped
    for match in re.findall(r"```(?:[a-zA-Z0-9_-]+)?\s*\n?(.*?)```", text, re.S):
        block = match.strip()
        if block:
            yield block
    start = text.find("{")
    while start >= 0:
        depth = 0
        in_string = False
        escaped = False
        for position in range(start, len(text)):
            char = text[position]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    yield text[start:position + 1]
                    break
        start = text.find("{", start + 1)


def _without_trailing_commas(text: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", text)


def _extract_json(text: str) -> dict | None:
    """从模型输出里取一个 JSON 对象。

    不假设整段就是 JSON：模型常先写解释、用围栏、或把示例写在正文里。逐个候选尝试，
    取能解析且最大的那个——正文里的示例通常比最终答案小，取最大能避免拿到示例。
    """
    best: tuple[int, dict] | None = None
    for candidate in _json_candidates(text):
        for variant in (candidate, _without_trailing_commas(candidate)):
            try:
                value = json.loads(variant)
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if isinstance(value, dict) and (best is None or len(variant) > best[0]):
                best = (len(variant), value)
            break
    return best[1] if best else None
