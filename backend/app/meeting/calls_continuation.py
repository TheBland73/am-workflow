"""被长度上限截断时的续写：判定、续写请求、用量累加与拼接。

从 `calls.py` 拆出（行为零变化）：判定/指令/拼接本身与文档 Agent 共用一份
（`app.engine.continuation`），这里只留会议侧的适配与"接着要"的循环。
"""
from __future__ import annotations

import asyncio
import time

from app.engine.continuation import (
    CONTINUE_INSTRUCTION,
    MAX_CONTINUATIONS,
    TAIL_CHARS,
    looks_truncated,
    stitch,
)
from app.llm.pool import ProviderError
from app.llm.types import Message, Usage
from app.meeting.calls_output import _facade
from app.meeting.calls_progress import _thinking
from app.meeting.prompts import BASE_SYSTEM_PROMPT
from app.meeting.session import MeetingSession

# 续写不是无限重试：两段足够接上绝大多数被腰斩的长文，再多就是模型在原地打转。
# 判定/指令/拼接与文档 Agent 共用一份（app.engine.continuation），这里只留适配。
_CONTINUATION_TAIL = TAIL_CHARS


def _looks_truncated(result, cap: int) -> bool:
    """这次输出是不是被长度上限截断（stop_reason 优先，缺失时退回顶满上限的启发式）。"""
    return looks_truncated(getattr(result, "stop_reason", ""),
                           result.usage.output_tokens, cap)


_merge_continuation = stitch      # 兼容旧名：整篇重写与接续尾巴由 stitch 分流


async def _continued_output(mtg: MeetingSession, participant: dict, *, kind: str,
                            turn_kind: str, model, built, result, cap: int,
                            temperature: float) -> tuple[str, Usage, str, int, bool]:
    """被截断就接着要：最多 MAX_CONTINUATIONS 轮。

    返回 (正文, 累计用量, 停止原因, 轮数, 最终是否仍截断)。「仍截断」单独返回而不是
    从最后一次结果临时算：续写返回空正文或无法推进时会提前停，此时上一轮的截断状态
    才是真相，按空回复判会把它伪装成「写完了」。
    """
    content = result.content
    usage = Usage(input_tokens=result.usage.input_tokens,
                  output_tokens=result.usage.output_tokens,
                  cached_tokens=result.usage.cached_tokens)
    stop_reason = str(getattr(result, "stop_reason", "") or "")
    truncated = _looks_truncated(result, cap)
    rounds = 0
    while truncated and rounds < MAX_CONTINUATIONS:
        rounds += 1
        started = time.monotonic()
        heartbeat = asyncio.create_task(
            _thinking(mtg, participant, kind=kind, turn_kind=turn_kind, since=started))
        try:
            result = await _facade().run_agent(
                run_id=mtg.run_id, node_id=mtg.node_id, attempt_id=mtg.ctx.attempt_id,
                model=model, system_prompt=BASE_SYSTEM_PROMPT, user_prompt="", toolbox=None,
                max_steps=1, temperature=temperature, quiet=True,
                token_extra={"meeting_id": mtg.meeting_id, "continuation": rounds},
                extra_messages=[
                    *built.messages[1:],
                    Message(role="assistant", content=content[-_CONTINUATION_TAIL:]),
                    Message(role="user", content=CONTINUE_INSTRUCTION),
                ])
        except ProviderError as exc:
            # 续写这段没打通：已经写出的正文照样落盘（下面的截断告警会说明它不完整），
            # 不为了一段续写把整次发言判死、让节点把整场会议重跑一遍。
            await _facade().emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "warn",
                "message": f"【{participant['display_name']}】续写第 {rounds} 段失败，"
                           f"保留已有正文：{exc}"[:300]})
            break
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
        usage.input_tokens += result.usage.input_tokens
        usage.output_tokens += result.usage.output_tokens
        usage.cached_tokens += result.usage.cached_tokens
        if not result.content.strip():
            # 续写返回空正文（多半是思考把额度又吃光了）：保留已有正文与截断状态退出
            break
        merged = _merge_continuation(content, result.content)
        if merged == content:
            # 一个字符都没接上（模型把上一段又写了一遍）：再问只会拿到同样的东西
            break
        content = merged
        stop_reason = str(getattr(result, "stop_reason", "") or "")
        truncated = _looks_truncated(result, cap)
    return content, usage, stop_reason, rounds, truncated
