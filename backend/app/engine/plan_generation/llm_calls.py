"""LLM 调用、输出预算与截断续写：从 plan_generation 拆出的子模块。"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.db.base import session_scope
from app.db.models import Plan
from app.engine.plan_bus import plan_bus
from app.models.pool import pool
from app.models.types import GenParams, Message, ProviderError

from .errors import _Aborted
from .json_parse import _extract_json, _salvage_tasks
from .prompts import (
    CONTINUE_PROMPT,
    _CONTINUATION_INPUT,
    _CONTINUATION_ROUNDS,
    _GENEROUS_OUTPUT_TOKENS,
    _INPUT_TOKEN_ESTIMATE,
    _MIN_OUTPUT_TOKENS,
)

log = logging.getLogger("am-workflow.plan")


@dataclass
class _CallResult:
    text: str = ""
    reasoning: str = ""
    finish_reason: str = ""
    reasoning_tokens: int = 0
    output_tokens: int = 0
    budget: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def truncated(self) -> bool:
        return _is_length_stop(self.finish_reason)


# 三家协议对「输出被拦腰截断」的说法不一样：OpenAI 说 length、Anthropic 说 max_tokens、
# Gemini 说 MAX_TOKENS，还有的网关写 token_limit / max_output_tokens。
# 只认 "length" 会让非 OpenAI 供应商的截断完全不可见，续写一次都不会触发。
_LENGTH_STOPS = {"length", "max_tokens", "max_output_tokens", "token_limit",
                 "model_length", "max_content"}


def _is_length_stop(reason: str) -> bool:
    return str(reason or "").strip().lower().replace("-", "_") in _LENGTH_STOPS


def _estimate_input_tokens(messages: list[Message]) -> int:
    """粗估输入 token：中文约 1 token/字，英文约 1 token/4 字符，取偏保守的 1/1.8。"""
    chars = sum(len(m.content or "") for m in messages)
    return int(chars / 1.8) + _INPUT_TOKEN_ESTIMATE


def _output_budgets(model, messages: list[Message]) -> list[int]:
    """候选输出预算，从宽到紧。

    先按上下文窗口给足（思考+正文都在其中），供应商若因超出上限拒绝，再退到配置值。
    """
    context = int(getattr(model, "context_window", 0) or 32768)
    cap = int(getattr(model, "max_output_tokens", 0) or 4096)
    room = max(_MIN_OUTPUT_TOKENS, context - _estimate_input_tokens(messages) - 512)
    generous = max(_MIN_OUTPUT_TOKENS, min(max(cap, _GENEROUS_OUTPUT_TOKENS), room))
    tight = max(_MIN_OUTPUT_TOKENS, min(cap, room))
    return [tight] if tight >= generous else [generous, tight]


def _budget_hint(model) -> str:
    return (
        f"当前模型 {getattr(model, 'display_name', '') or getattr(model, 'model_name', '?')}"
        f"（输出上限 {getattr(model, 'max_output_tokens', '?')} token，"
        f"上下文 {getattr(model, 'context_window', '?')}）"
    )


def _explain_empty(result: _CallResult, model) -> str:
    """正文为空时，把「为什么空」说清楚，而不是只报一句『没有 JSON』。"""
    if result.reasoning_tokens or len(result.reasoning) > 200:
        return (
            f"模型把输出预算全部用在思考上：推理 {result.reasoning_tokens or len(result.reasoning)} "
            f"token、正文 0 字（finish_reason={result.finish_reason or 'unknown'}）。"
            f"{_budget_hint(model)}。请改用非思考型模型，或降低设计规格长度后重试。"
        )
    if result.truncated:
        return (
            f"输出被截断：正文 {len(result.text)} 字后达到 max_tokens={result.budget} 上限。"
            f"{_budget_hint(model)}。"
        )
    return (
        f"模型未返回正文（字数 0，finish_reason={result.finish_reason or 'unknown'}）。"
        f"{_budget_hint(model)}。"
    )


def _plan_alive(plan_id: str) -> bool:
    """生成过程中计划可能被删除或被叫停；每个分片前确认一次。"""
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        return plan is not None and plan.status == "generating"


async def _stream_call(plan_id: str, adapter, model, messages: list[Message],
                       budget: int, temperature: float, json_mode: bool = True) -> _CallResult:
    """按给定预算流式取一次结果；顺带把正文增量推给前端。"""
    result = _CallResult(budget=budget)
    params = GenParams(
        model=model.model_name, temperature=temperature, max_tokens=budget,
        json_mode=bool(json_mode and getattr(model, "cap_json", False)),
    )
    sem = await pool.slot(model.provider)
    async with sem:
        async for event in adapter.stream(messages, None, params):
            if not _plan_alive(plan_id):
                # 不能返回空结果：上层会把「空」当成可重试的失败，白跑一遍。
                raise _Aborted(plan_id)
            if event.kind == "text_delta" and event.text:
                result.text += event.text
                await plan_bus.publish(
                    plan_id, "plan_token", {"text": event.text, "token": event.text}
                )
            elif event.kind == "reasoning_delta" and event.text:
                result.reasoning += event.text
            elif event.kind == "usage" and event.usage is not None:
                result.reasoning_tokens = event.usage.reasoning_tokens
                result.output_tokens = event.usage.output_tokens
            elif event.kind == "done":
                result.finish_reason = event.finish_reason or result.finish_reason
                if event.message is not None:
                    if event.message.content:
                        result.text = event.message.content
                    if event.message.reasoning:
                        result.reasoning = event.message.reasoning
                    # 非流式适配器（Anthropic / Gemini）把停止原因与用量挂在消息上
                    result.finish_reason = event.message.stop_reason or result.finish_reason
                    if event.message.usage is not None:
                        result.output_tokens = event.message.usage.output_tokens
                        result.reasoning_tokens = event.message.usage.reasoning_tokens
    return result


def _attempt_plan(model, messages: list[Message]) -> list[tuple[int, bool]]:
    """(预算, 是否用 JSON 模式) 的尝试序列。

    先按宽预算 + JSON 模式，退到登记上限；JSON 模式若被供应商拒绝，再给一轮不带它的兜底。
    """
    budgets = _output_budgets(model, messages)
    wants_json = bool(getattr(model, "cap_json", False))
    attempts = [(budget, wants_json) for budget in budgets]
    if wants_json:
        attempts.extend((budget, False) for budget in budgets)
    seen: set[tuple[int, bool]] = set()
    unique: list[tuple[int, bool]] = []
    for item in attempts:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


async def _generate_text(plan_id: str, adapter, model, messages: list[Message]) -> _CallResult:
    """按尝试序列逐档取结果：正文为空或供应商拒收时才换档。

    有正文就立刻返回，哪怕它被截断——换个更小的预算重问同一句话，只会得到更短的结果，
    真正该做的是接着写（见 `_complete_text`）。所以这里的换档只处理两种情况：供应商
    400（预算/JSON 模式不被接受）与正文为空。
    """
    attempts = _attempt_plan(model, messages)
    last: _CallResult | None = None
    for position, (budget, json_mode) in enumerate(attempts):
        try:
            result = await _stream_call(
                plan_id, adapter, model, messages, budget, 0.2, json_mode
            )
        except ProviderError as exc:
            if exc.status_code == 400 and position + 1 < len(attempts):
                log.info("plan %s 第 %d 次尝试被拒绝（budget=%d json=%s）：%s",
                         plan_id, position + 1, budget, json_mode, exc)
                continue
            raise
        if result.text:
            return result
        if result.reasoning:
            last = result
    if last is not None:
        return last
    raise ValueError("模型没有返回任何内容")


def _continuation_messages(messages: list[Message], partial: str) -> list[Message]:
    """续写请求：把上一轮的尾巴当 assistant 预填，只让它接着写没写完的部分。

    尾巴而不是全文，是因为续写只需要知道「断在哪」；整份回灌会把输入预算吃光，
    反而让下一轮更早截断。JSON 模式在这里必须关掉：多数供应商不允许 assistant 预填
    与 response_format 同时出现。
    """
    tail = partial[-_CONTINUATION_INPUT:] if len(partial) > _CONTINUATION_INPUT else partial
    return list(messages) + [
        Message(role="assistant", content=tail),
        Message(role="user", content=CONTINUE_PROMPT),
    ]


def _pick_richer(previous: str, candidate: str) -> tuple[str, bool]:
    """续写结果合并：模型有时接着写，有时重头又写一遍，取信息更多的那份。

    判据是「能整体解析 > 拼接后能解析 > 抢救出的任务更多」，不是无脑拼接——两个各自
    完整的 JSON 接在一起只会在中间多出一段垃圾，反而更难解析。返回 (文本, 是否有进展)，
    没有进展就停止续写，避免同一段输入反复要。
    """
    previous = previous or ""
    candidate = (candidate or "").strip()
    if not candidate:
        return previous, False
    for text in (candidate, previous):
        try:
            _extract_json(text)
            return text, True
        except ValueError:
            continue
    joined = previous.rstrip() + candidate.lstrip()
    try:
        _extract_json(joined)
        return joined, True
    except ValueError:
        pass
    old_count = len(_salvage_tasks(previous))
    joined_count = len(_salvage_tasks(joined))
    new_count = len(_salvage_tasks(candidate))
    if new_count > max(old_count, joined_count):
        return candidate, True
    if joined_count > old_count:
        return joined, True
    return previous, False


async def _complete_text(plan_id: str, adapter, model,
                         messages: list[Message]) -> _CallResult:
    """拿到「尽量完整」的一次输出：先正常生成，被截断就接着写。

    一次调用的输出长度受限于模型单次上限（思考 token 也占这个额度）。任务清单本身
    可能比这个额度长——40 个任务、每个 200 字描述，正文就要一万多 token。所以截断
    之后不是立刻放弃或降级成「抢救半份」，而是带着断点续写，把额度一段段用完。
    """
    result = await _generate_text(plan_id, adapter, model, messages)
    rounds = 0
    while result.truncated and result.text and rounds < _CONTINUATION_ROUNDS:
        rounds += 1
        await plan_bus.publish(
            plan_id, "plan_token",
            {"text": f"\n[输出被截断，正在续写第 {rounds} 段]\n"},
        )
        budgets = _output_budgets(model, messages)
        budget = budgets[-1] if budgets else _MIN_OUTPUT_TOKENS
        try:
            extra = await _stream_call(
                plan_id, adapter, model,
                _continuation_messages(messages, result.text), budget, 0.2, False,
            )
        except ProviderError as exc:
            log.info("plan %s 续写第 %d 段失败：%s", plan_id, rounds, exc)
            result.notes.append(f"续写第 {rounds} 段失败：{exc}")
            break
        merged, progressed = _pick_richer(result.text, extra.text)
        result.notes.append(f"续写第 {rounds} 段{'成功' if progressed else '无进展'}")
        if not progressed:
            break
        result.text = merged
        result.finish_reason = extra.finish_reason or ""
        result.reasoning_tokens += extra.reasoning_tokens
        result.output_tokens += extra.output_tokens
        try:
            _extract_json(merged)
            result.finish_reason = "stop"
            break
        except ValueError:
            continue
    return result


def _diag(message: str, result: _CallResult) -> ValueError:
    """把诊断字段挂在异常上带出去。

    上层只需要一句人话做错误文案，但排查必须看到 finish_reason / 推理 token / 预算。
    用属性而不是自定义异常类：调用方仍按 ValueError 处理，不必改契约。
    """
    exc = ValueError(message)
    exc.result = result  # type: ignore[attr-defined]
    return exc
