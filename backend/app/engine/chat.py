"""单步对话：一次模型调用，不给工具、不循环（P3-2b）。

裁决（写核对要点、下判词）和会议的每一轮发言只需要「问一句、拿一段文本」。这条路径
过去借道 ``agent_loop.run_agent(max_steps=1)``，但工具循环是 P3-2 要删掉的对象，问答不该
跟着陪葬：模型调用搬到这里，``agent_loop`` 只剩下节点执行那一条路。

``_call_stream`` 留在本模块：它是「调一次模型」的唯一实现，token 事件也从这里发。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.config import settings
from app.db.base import session_scope
from app.db.models import Message as MessageRow
from app.engine.events import emit, emit_token
from app.engine.params import output_cap_for
from app.engine.usage import add_attempt_usage, consume_run_budget
from app.llm.budget import ContextBudget
from app.llm.pool import ModelInfo, pool
from app.llm.types import GenParams, Message, Usage

__all__ = ["AgentExceededError", "AgentResult", "call_stream", "complete", "save_message"]


class AgentExceededError(RuntimeError):
    """一次调用没拿到完整回复。单步路径不给循环，所以这里不再有「步数用尽」。"""


@dataclass
class AgentResult:
    content: str
    usage: Usage
    steps: int
    stopped_by: str
    # 供应商给出的停止原因（stop / length / max_tokens ...）。上层据此判断「被截断」：
    # 只看 usage 顶满额度会在网关不回报用量时失明，会议发言也就不会续写。
    stop_reason: str = ""


def save_message(node_id: int, attempt_id: int, role: str, content: str,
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


async def call_stream(model: ModelInfo, messages: list[Message], schemas: list[dict] | None,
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


async def complete(*, run_id: str, node_id: int, attempt_id: int, model: ModelInfo,
                   system_prompt: str, user_prompt: str, temperature: float = 0.4,
                   quiet: bool = False, token_extra: dict | None = None,
                   extra_messages: list[Message] | None = None) -> AgentResult:
    """问一句、拿一段文本。没有工具、没有第二步、不看 ``AGENT_ENGINE``。

    调用方的消息就是全部输入：``extra_messages`` 给了就原样用（会议自己管冻结区前缀），
    否则按「系统在前、用户在后」拼两条。
    """
    output_cap, cap_error = output_cap_for(model)
    if cap_error and not quiet:
        await emit(run_id, "node_log", node_id,
                   {"level": "warn",
                    "message": f"模型的输出上限配置不生效（按 {output_cap} 兜底）：{cap_error}"[:300]})
    messages = [Message(role="system", content=system_prompt)]
    messages += extra_messages if extra_messages is not None else [
        Message(role="user", content=user_prompt)]
    budget = ContextBudget(model.context_window, output_cap)
    params = GenParams(
        model=model.model_name,
        temperature=temperature,
        max_tokens=max(output_cap, budget.max_output),
    )
    if not quiet:
        await emit(run_id, "node_log", node_id,
                   {"level": "info", "message": f"单步对话：请求模型 {model.display_name}"})
    message, usage = await call_stream(model, messages, None, params,
                                       run_id=run_id, node_id=node_id, token_extra=token_extra)
    add_attempt_usage(attempt_id, usage, model_id=model.id)
    consume_run_budget(run_id, usage)
    if usage.total and not quiet:
        await emit(run_id, "node_log", node_id,
                   {"level": "debug",
                    "message": f"tokens in/out = {usage.input_tokens}/{usage.output_tokens}"})
    save_message(node_id, attempt_id, "assistant", message.content,
                 [{"id": c.id, "name": c.name, "args": c.args} for c in message.tool_calls])
    return AgentResult(content=message.content, usage=usage, steps=1, stopped_by="final",
                       stop_reason=message.stop_reason or "")
