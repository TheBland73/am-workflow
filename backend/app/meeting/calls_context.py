"""上下文压缩：滚动摘要的存取、前缀指纹与"这次发什么"的视图装配。

从 `calls.py` 拆出（行为零变化）：压缩只改这次发出的视图，不改纪要；摘要按"会议 + 轮次"
存进会议状态，同一轮的并行发言与后续发言直接复用，不重复摘要。
"""
from __future__ import annotations

import hashlib

from app.artifacts.store import strip_outer_fence
from app.conversation.builder import Segment
from app.conversation.compact import (
    SUMMARY_PREFIX,
    CompactionStats,
    estimate_messages,
    summary_of,
)
from app.conversation.policy import DEFAULT_POLICY, policy_for_run
from app.conversation.store import record_compaction
from app.engine.usage import BudgetExceededError
from app.llm.budget import ContextBudget, estimate_tokens, truncate_to_tokens
from app.llm.types import Message
from app.meeting.calls_output import _facade
from app.meeting.prompts import BASE_SYSTEM_PROMPT, call_tag
from app.meeting.session import MeetingSession

_TAIL_RESERVE = 300          # 尾部指令很短，压缩判断时按固定值预留
_SUMMARIZER = "你是会议记录员，负责把较早的发言压成摘要。"


async def _summarize_exchanges(mtg: MeetingSession, model, text: str) -> str:
    """把较早的逐字发言压成摘要。也走工具循环并带调用标识，Mock 与测试替身按标识路由。"""
    input_budget = ContextBudget(model.context_window, model.max_output_tokens).input_budget
    prompt = (
        f"{_SUMMARIZER}\n\n"
        "把下面这些会议发言压成一段摘要。保留：已经确定的结论及其理由、还没解决的问题、"
        "谁坚持什么。不要加入原文没有的信息。只输出摘要正文，不要标题。\n\n"
        f"{truncate_to_tokens(text, int(input_budget * 0.6))}\n\n{call_tag('summarize')}")
    result = await _facade().run_agent(
        run_id=mtg.run_id, node_id=mtg.node_id, attempt_id=mtg.ctx.attempt_id, model=model,
        system_prompt=BASE_SYSTEM_PROMPT, user_prompt=prompt, toolbox=None,
        max_steps=1, temperature=0.2, quiet=True,
        token_extra={"meeting_id": mtg.meeting_id})
    summary = strip_outer_fence(result.content).strip()
    if not summary:
        # 空摘要会顶掉滚动摘要里此前的内容（与 A3 的 make_summarizer 同一口径）
        raise RuntimeError("摘要模型返回了空正文")
    return summary


def _prefix_hash(append: list[Segment]) -> str:
    """已压进摘要的那一段追加内容的指纹：内容或顺序变了，旧摘要就不能再用。"""
    digest = hashlib.sha256()
    for segment in append:
        digest.update(segment.role.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(segment.text.encode("utf-8"))
        digest.update(b"\x01")
    return digest.hexdigest()


def _stored_compaction(mtg: MeetingSession) -> dict | None:
    """这一轮存下的压缩结果；轮次不对、内容缺失或形状不对都当没有。"""
    stored = mtg.state().get("compaction")
    if not isinstance(stored, dict):
        return None
    try:
        round_no = int(stored.get("round") or 0)
    except (TypeError, ValueError):
        return None
    if round_no != mtg.meeting_round():
        return None
    if not isinstance(stored.get("covered_len"), int) or not stored.get("summary"):
        return None
    return stored


def _covered_len(append: list[Segment], stored: dict | None) -> int | None:
    """存下的摘要覆盖了 append 的前多少条；前缀对不上就不复用。"""
    if stored is None:
        return None
    covered = stored["covered_len"]
    if covered <= 0 or covered > len(append):
        return None
    if _prefix_hash(append[:covered]) != stored.get("prefix_hash"):
        return None
    return covered


def _assembled(segments: list[Segment], summary: str, kept: list[Segment],
               previous: list[Segment]) -> list[Segment]:
    """把冻结段、一条摘要、未覆盖的追加段与上一版方案拼成这次的视图。"""
    return ([s for s in segments if s.kind == "frozen"]
            + [Segment("append", SUMMARY_PREFIX + summary, name="交锋摘要")]
            + list(kept) + previous)


async def _fit(mtg: MeetingSession, model, segments: list[Segment],
               input_budget: int, tail_reserve: int = _TAIL_RESERVE) -> list[Segment]:
    """追加区占到压缩阈值时，把其中较早的发言压成一条摘要。只改这次发出的视图，不改纪要。

    压缩只动追加区：冻结区（章程、人设、账本快照）是前缀缓存命中的部分，本轮内逐字节不变。
    摘要按"会议 + 轮次"存进会议状态：同一轮的并行发言与后续发言直接复用，不重复摘要。
    摘要失败时按原视图继续——压缩只是优化，不该让一次发言作废；预算耗尽是例外。
    tail_reserve 是这次调用尾部指令的估算占用，由调用方按实际指令文本给出。
    """
    try:
        policy = policy_for_run(mtg.run_id)
    except Exception:
        policy = DEFAULT_POLICY
    # 上一版方案不能压缩也不能截短：修订必须在看到全文的前提下进行（与 C2 的预算口径一致）
    previous = [s for s in segments if s.name == "上一版方案"]
    append = [s for s in segments if s.kind == "append" and s.name != "上一版方案"]
    fixed = estimate_tokens(BASE_SYSTEM_PROMPT) + sum(
        estimate_tokens(s.text) for s in segments if s.kind == "frozen")
    fixed += sum(estimate_tokens(s.text) for s in previous)
    threshold = policy.compact_at * input_budget
    size = fixed + sum(estimate_tokens(s.text) for s in append) + tail_reserve
    if size < threshold:
        return segments
    # 并行发言会同时进来：串行进出，后来者读到刚存下的摘要就直接复用
    async with mtg.compaction_lock():
        stored = _stored_compaction(mtg)
        covered = _covered_len(append, stored)
        if covered:
            base = [Message(role="system", content="系统"),
                    Message(role="user", content=SUMMARY_PREFIX + stored["summary"])]
            base += [Message(role=s.role, content=s.text) for s in append[covered:]]
            if fixed + estimate_messages(base) + tail_reserve < threshold:
                # 摘要 + 尚未覆盖的发言已经装得下：不再调摘要
                return _assembled(segments, stored["summary"], append[covered:], previous)
        else:
            base = [Message(role="system", content="系统")]
            base += [Message(role=s.role, content=s.text) for s in append]
        stats = CompactionStats()
        # 分块大小跟着摘要模型的实际预算走：块比摘要器能吃的还大时，
        # 摘要器入口的兜底截断会把块尾内容砍掉，而 covered_len 仍声称已覆盖
        summarizer_budget = ContextBudget(model.context_window,
                                          model.max_output_tokens).input_budget
        chunk_tokens = max(256, int(summarizer_budget * 0.6) - 512)

        async def report_progress(index: int, total: int | None) -> None:
            done = f"/{total}" if total else ""
            await _facade().emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "info", "message": f"压缩上下文：第 {index}{done} 块"})

        try:
            compacted, before, after = await _facade().compact_messages(
                base, summarize=lambda text: _summarize_exchanges(mtg, model, text),
                input_budget=max(1, input_budget - fixed - tail_reserve), policy=policy,
                chunk_tokens=chunk_tokens,
                stats=stats, on_progress=report_progress)
        except BudgetExceededError:
            raise
        except Exception as exc:
            await _facade().emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "warn", "message": f"会议上下文压缩失败，按原内容继续：{exc}"[:300]})
            return segments
        if compacted is base:
            # 没有可压的内容（例如保留条数已经覆盖全部追加段）
            if covered:
                return _assembled(segments, stored["summary"], append[covered:], previous)
            return segments
        new_covered = (covered or 0) + stats.cut - (1 if covered else 0)
        summary = (summary_of(compacted) or "")[len(SUMMARY_PREFIX):]
        kept_source = append[new_covered:]
        kept = []
        for offset, message in enumerate(compacted[2:]):
            name = kept_source[offset].name if offset < len(kept_source) else "较早发言"
            kept.append(Segment("append", message.content, role=message.role, name=name))
        mtg.set_state(compaction={
            "round": mtg.meeting_round(), "covered_len": new_covered,
            "prefix_hash": _prefix_hash(append[:new_covered]), "summary": summary})
        try:
            await record_compaction(
                run_id=mtg.run_id, node_id=mtg.node_id, attempt_id=mtg.ctx.attempt_id,
                scope="meeting", summary=summary, before_tokens=before + fixed,
                after_tokens=after + fixed, calls=stats.calls,
                summarized_tokens=stats.summarized_tokens)
        except Exception as exc:
            # 留痕失败不该让这次发言作废：摘要已经进状态，下一次调用照常复用
            await _facade().emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "warn", "message": f"压缩留痕失败（摘要照用）：{exc}"[:300]})
        # 摘要段不参与常规缩段：它是视图里早期内容的唯一载体，被静默截短就是内容丢失
        return ([s for s in segments if s.kind == "frozen"]
                + [Segment("append", SUMMARY_PREFIX + summary, name="交锋摘要",
                           shrinkable=False)]
                + kept + previous)
