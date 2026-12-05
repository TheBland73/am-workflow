"""角色发言：拼装上下文 → 调模型 → 落盘 → 推事件。

会议里的每一次模型调用都走 speak()。上下文按 冻结 → 追加 → 尾部 排好交给装配器，
调用标识追加在最后。模型调用复用工具循环 run_agent（单步、无工具），从而沿用它的
流式输出、用量记账与预算扣减。

一次调用发出去的内容，顺序固定（详设 §7.7、§10.1）：
系统提示（全体共用）→ 会议章程（全体相同）→ 角色人设 → 账本快照（本轮不变）→
本轮的逐字发言（只追加）→ 尾部指令。前面的段在两次调用之间逐字节不变，前缀缓存才能命中。

实现按「结构化解剖 / 模型解析 / 过程可见性 / 续写 / 上下文压缩」拆到同目录的
`calls_output.py`、`calls_models.py`、`calls_progress.py`、`calls_continuation.py`、
`calls_context.py`，本文件仍是唯一出口：调用方 `from app.meeting.calls import X` 一行都不用改。
"""
from __future__ import annotations

# ruff: noqa: F401  本模块是 calls 的对外面：下面既有自用导入，也有为重导出保留的导入
import asyncio
import hashlib
import time
from collections.abc import Callable

from app.artifacts.store import strip_outer_fence
from app.conversation.builder import Segment
from app.conversation.compact import (
    SUMMARY_PREFIX,
    CompactionStats,
    compact_messages,
    estimate_messages,
    summary_of,
)
from app.conversation.policy import DEFAULT_POLICY, policy_for_run
from app.conversation.store import record_compaction
from app.engine.agent_loop import _extract_json, run_agent
from app.engine.continuation import (
    CONTINUE_INSTRUCTION,
    MAX_CONTINUATIONS,
    TAIL_CHARS,
    looks_truncated,
    stitch,
)
from app.engine.events import emit
from app.engine.runners import NodeFailureError
from app.engine.usage import BudgetExceededError
from app.llm.budget import ContextBudget, estimate_tokens, truncate_to_tokens
from app.llm.pool import ProviderError, pool
from app.llm.types import Message, Usage
from app.meeting import store
from app.meeting.prompts import BASE_SYSTEM_PROMPT, call_tag, persona_block
from app.meeting.session import MeetingSession

from .calls_context import (
    _SUMMARIZER,
    _TAIL_RESERVE,
    _assembled,
    _covered_len,
    _fit,
    _prefix_hash,
    _stored_compaction,
    _summarize_exchanges,
)
from .calls_continuation import (
    _CONTINUATION_TAIL,
    _continued_output,
    _looks_truncated,
    _merge_continuation,
)
from .calls_models import _model_for, meeting_input_budget
from .calls_output import (
    JSON_REPAIR_INSTRUCTION,
    CallOutputError,
    Validator,
    _repair_prompt,
    parse_structured,
)
from .calls_progress import (
    THINK_HEARTBEAT_S,
    _phase,
    _record_error_turn,
    _thinking,
)


async def speak(mtg: MeetingSession, participant: dict, *, kind: str, turn_kind: str,
                segments: list[Segment], instruction: str,
                charter: list[Segment] | None = None,
                structured: Validator | None = None, decision_point_id: int | None = None,
                temperature: float = 0.4, turn_round: int | None = None,
                drain: bool = True) -> dict:
    """让一个参会者发言一次。

    返回 {"turn_id", "content", "data", "truncated", "stop_reason", "output_tokens",
    "continuations"}：前三个是原有契约；后四个记录「这次有没有写完」，供上层决定是否
    重发或提示（自由文本被长度上限腰斩时会自动续写，最多 MAX_CONTINUATIONS 轮）。

    发出去的上下文依次是：共用的系统提示 → 会议章程（所有角色相同，由协议经 charter 传入）→
    这个角色的人设 → segments（账本快照与本轮的逐字发言）→ 尾部的指令与调用标识。
    这样排是为了前缀缓存（详设 §10.1）：从开头到人设之前，全体角色的内容完全相同。
    """
    if drain:
        await drain_interventions(mtg)
    model = _model_for(participant)
    persona = Segment("frozen", persona_block(participant),
                      name=f"角色人设:{participant.get('id')}")
    segments = [s for s in [*list(charter or []), persona, *list(segments)] if s.text.strip()]
    budget = ContextBudget(model.context_window, model.max_output_tokens)
    cap = budget.max_output
    tail_text = f"{instruction}\n\n{call_tag(kind)}"
    # 尾部预留按这次调用实际指令的长度估算，压缩判断不再用一个粗的固定值
    segments = await _fit(mtg, model, segments, budget.input_budget,
                          tail_reserve=estimate_tokens(tail_text) + 64)
    tail = Segment("tail", tail_text, name="instruction")
    built = mtg.builder.build([*segments, tail], system=BASE_SYSTEM_PROMPT,
                              input_budget=budget.input_budget)
    if built.truncated:
        # 上一版方案被截短意味着修订会丢掉后半篇：宁可失败，也不静默写回残缺内容
        if any("上一版方案" in name for name in built.truncated):
            raise NodeFailureError("上一版建设方案超出上下文预算，无法在保留全文的前提下修订", fatal=True)
        await emit(mtg.run_id, "node_log", mtg.node_id, {
            "level": "warn",
            "message": f"上下文超出预算，已截短：{'、'.join(built.truncated)}"[:300]})
    if built.frozen_changed:
        await emit(mtg.run_id, "context_prefix_changed", mtg.node_id,
                   {"meeting_id": mtg.meeting_id, "segments": built.frozen_changed})
    speaker_id = participant["id"]
    speaker_name = participant["display_name"]
    started = time.monotonic()
    heartbeat = asyncio.create_task(
        _thinking(mtg, participant, kind=kind, turn_kind=turn_kind, since=started))
    try:
        result = await run_agent(
            run_id=mtg.run_id, node_id=mtg.node_id, attempt_id=mtg.ctx.attempt_id, model=model,
            system_prompt=BASE_SYSTEM_PROMPT, user_prompt="", toolbox=None, max_steps=1,
            temperature=temperature, quiet=True,
            token_extra={"meeting_id": mtg.meeting_id},
            extra_messages=built.messages[1:])
    except BaseException as exc:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)
        if isinstance(exc, ProviderError):
            # 供应商这通电话没打通：留下一条可见的错误发言，再按节点失败上抛。
            # 不这么做的话，页面除了「正在思考」什么也看不到，节点却已经在重试或失速。
            await _record_error_turn(mtg, speaker_name, kind=kind, model=model, error=exc)
            raise NodeFailureError(str(exc)) from exc
        raise
    heartbeat.cancel()
    await asyncio.gather(heartbeat, return_exceptions=True)
    if not result.content.strip():
        # 思考型模型可能把输出额度全花在推理上：空正文不算说完，一行都不落，
        # 让节点级重试重新发言。不留空壳，前端也就永远看不到空气泡。
        raise CallOutputError("模型返回了空正文（可能把输出额度用在了推理上）")
    content = result.content
    stop_reason = str(getattr(result, "stop_reason", "") or "")
    usage = Usage(input_tokens=result.usage.input_tokens,
                  output_tokens=result.usage.output_tokens,
                  cached_tokens=result.usage.cached_tokens)
    continuations = 0
    truncated = False
    if structured is None:
        # 自由文本（整篇方案、长篇发言）被腰斩时供应商不会报错：接着要，别把半篇当全文
        content, usage, stop_reason, continuations, truncated = await _continued_output(
            mtg, participant, kind=kind, turn_kind=turn_kind, model=model, built=built,
            result=result, cap=cap, temperature=temperature)
    if structured:
        data = None
        for attempt in (1, 2):
            try:
                data = parse_structured(result.content, structured)
                break
            except CallOutputError as problem:
                if attempt == 2:
                    raise
                # 不合要求只重发这一句：节点级重试会把整场会议（前面所有轮次）推倒重来，
                # 代价是分钟级。JSON 都没解析出来要重发；JSON 合法但语义错的同样要重发——
                # 后者多半是模型没看到示例（例如「格式同上」指向的示例已被上下文过滤），
                # 补发时把这一步要求的写法原文带上，它才改得动。
                await emit(mtg.run_id, "node_log", mtg.node_id, {
                    "level": "warn",
                    "message": (f"【{speaker_name}】的输出不合要求（{problem}），"
                                "已要求按格式重发一次")[:300]})
                started = time.monotonic()
                heartbeat = asyncio.create_task(
                    _thinking(mtg, participant, kind=kind, turn_kind=turn_kind, since=started))
                try:
                    result = await run_agent(
                        run_id=mtg.run_id, node_id=mtg.node_id, attempt_id=mtg.ctx.attempt_id,
                        model=model, system_prompt=BASE_SYSTEM_PROMPT, user_prompt="",
                        toolbox=None, max_steps=1, temperature=temperature, quiet=True,
                        token_extra={"meeting_id": mtg.meeting_id, "repair": True},
                        extra_messages=[
                            *built.messages[1:],
                            Message(role="assistant", content=result.content[-4000:]),
                            Message(role="user",
                                    content=_repair_prompt(instruction, problem)),
                        ])
                except BaseException as failure:
                    heartbeat.cancel()
                    await asyncio.gather(heartbeat, return_exceptions=True)
                    if isinstance(failure, ProviderError):
                        await _record_error_turn(mtg, speaker_name, kind=kind, model=model,
                                                 error=failure)
                        raise NodeFailureError(str(failure)) from failure
                    raise
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
                if not result.content.strip():
                    raise CallOutputError("按格式重发时模型返回了空正文") from problem
                # 补发后的解析同样在 try 里：解析器这次再抛，按补发失败处理，
                # 而不是让异常从 try 外面穿出去
        # 结构化路径只认最终那次结果（补发成功就用补发的内容与用量），告警也按它判
        content, usage = result.content, result.usage
        stop_reason = str(getattr(result, "stop_reason", "") or "")
        truncated = _looks_truncated(result, cap)
    else:
        data = None
    if truncated:
        # 续写也写不完：正文照样落盘，但必须让人知道它不完整，而不是静默当成写完
        message = (f"【{speaker_name}】的输出被截断（finish_reason="
                   f"{stop_reason or 'unknown'}，累计输出 {usage.output_tokens} token，"
                   f"续写 {continuations} 次）；本次发言可能不完整，"
                   "请调大模型的最大输出后重试这一步")
        await emit(mtg.run_id, "node_log", mtg.node_id,
                   {"level": "warn", "message": message[:300]})
    # 正文与用量同一次落盘：发言行一出现就是完整的，前端按 since_seq 增量拉取不会先拿到空行。
    turn_id = store.add_turn(
        mtg.meeting_id, round=turn_round or mtg.round_no(), phase=_phase(mtg),
        speaker_id=speaker_id, speaker_name=speaker_name, kind=turn_kind,
        decision_point_id=decision_point_id, content=content, structured=data,
        tokens_in=usage.input_tokens, tokens_out=usage.output_tokens,
        cached_tokens=usage.cached_tokens, model_id=model.id)
    await emit(mtg.run_id, "meeting_turn_started", mtg.node_id, {
        "meeting_id": mtg.meeting_id, "turn_id": turn_id, "speaker": speaker_name,
        "speaker_id": speaker_id, "kind": turn_kind, "decision_point_id": decision_point_id,
        "seq": store.turn_seq(mtg.meeting_id, turn_id),        # 会议内的序号，与发言增量接口同一套
        "call": kind})
    await emit(mtg.run_id, "meeting_turn_finished", mtg.node_id, {
        "meeting_id": mtg.meeting_id, "turn_id": turn_id, "speaker": speaker_name,
        "kind": turn_kind, "tokens_in": usage.input_tokens,
        "tokens_out": usage.output_tokens, "cached_tokens": usage.cached_tokens,
        "summary": content[:200]})
    await emit(mtg.run_id, "node_log", mtg.node_id,
               {"level": "info", "message": f"【{speaker_name}】{content[:200]}"})
    return {"turn_id": turn_id, "content": content, "data": data, "truncated": truncated,
            "stop_reason": stop_reason, "output_tokens": usage.output_tokens,
            "continuations": continuations}


async def reuse_or_speak(mtg: MeetingSession, key: str, *, require_data: bool = False,
                         **kwargs) -> dict:
    """步骤的模型调用只做一次：状态里记着这一步的发言就直接复用。

    复用键在发言之前先认领（记下当时的发言行数）：崩溃落在"发言落盘、编号写上"之间时，
    重入按"认领之后才落盘"找回这一次的发言，不重复调用模型。
    """
    turns = dict(mtg.state().get("step_turns") or {})
    remembered = turns.get(key)
    if isinstance(remembered, int):
        found = store.get_turn(mtg.meeting_id, remembered)
        if found is not None and (found.get("data") is not None or not require_data):
            return found
    elif isinstance(remembered, dict):
        found = store.find_turn(mtg.meeting_id, phase=mtg.meeting()["phase"],
                                round=int(kwargs.get("turn_round") or mtg.round_no()),
                                kind=kwargs.get("turn_kind"),
                                speaker_id=kwargs["participant"]["id"],
                                after_seq=int(remembered.get("seq") or 0))
        if found is not None and (found.get("data") is not None or not require_data):
            return found
    turns = dict(mtg.state().get("step_turns") or {})
    turns[key] = {"seq": store.count_turns(mtg.meeting_id)}     # 认领：只认这次调用之后的发言
    mtg.set_state(step_turns=turns)
    result = await speak(mtg, **kwargs)
    turns = dict(mtg.state().get("step_turns") or {})
    turns[key] = result["turn_id"]
    mtg.set_state(step_turns=turns)
    return result


def forget_turn(mtg: MeetingSession, key: str) -> None:
    """丢掉一个复用键：这一步的发言已被程序判为不合格，重试时要重新调用模型。"""
    turns = dict(mtg.state().get("step_turns") or {})
    if turns.pop(key, None) is not None:
        mtg.set_state(step_turns=turns)


async def speak_many(mtg: MeetingSession, calls: list[dict], *,
                     resumable: bool = True) -> list[dict]:
    """多个参会者并行发言，结果顺序与 calls 一致。

    resumable 为真时，这一步这一轮里已经有完整发言的参会者不再调用，直接取回原发言。
    轮次取 calls 里的 turn_round，没给时取节点级轮次。
    """
    if not calls:
        return []
    rounds = {call.get("turn_round") or mtg.round_no() for call in calls}
    kinds = {call["turn_kind"] for call in calls}
    if len(rounds) > 1 or len(kinds) > 1:
        raise ValueError("同一批并行发言必须属于同一轮、同一类型")
    phase, round_no = _phase(mtg), rounds.pop()
    kind = kinds.pop()
    done: set[int] = set()
    if resumable:
        done = store.completed_speakers(mtg.meeting_id, phase=phase, round=round_no, kind=kind)
    results: list[dict | None] = [None] * len(calls)
    pending: list[int] = []
    for index, call in enumerate(calls):
        speaker_id = call["participant"]["id"]
        if speaker_id in done:
            found = store.find_turn(mtg.meeting_id, phase=phase, round=round_no,
                                    kind=kind, speaker_id=speaker_id)
            if found is not None:
                results[index] = found
                continue
        pending.append(index)
    if pending:
        await drain_interventions(mtg)
    # 一名发言者失败时不留下同组的孤儿调用：取消其余任务，重试时不会出现重复发言
    tasks = [asyncio.create_task(speak(mtg, drain=False, **calls[index]))
             for index in pending]
    try:
        outputs = await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    for index, output in zip(pending, outputs, strict=False):
        results[index] = output
    if any(result is None for result in results):
        raise RuntimeError("并行发言的结果不完整")
    return results


async def drain_interventions(mtg: MeetingSession) -> bool:
    """取出排队中的插话，写成用户发言，并让主持人回应一次。返回是否有插话。

    评审、需求确认会议没有主持人，由主席代为回应。状态改为"已注入"要等回应成功之后：
    回应失败时插话仍在队列里，下次重试会复用已经写下的那条用户发言，不会重复，
    也不会出现"标了已注入却没回应"。
    """
    queued = store.take_queued_interventions(mtg.meeting_id)
    if not queued:
        return False
    phase = _phase(mtg)
    round_no = mtg.round_no()
    existing = {turn["content"]: turn["id"] for turn in store.round_turns(
        mtg.meeting_id, round=round_no, kinds=["user_intervention"])}
    pairs: list[tuple[int, int]] = []
    for item in queued:
        turn_id = existing.get(item["content"])
        if turn_id is None:
            turn_id = store.add_turn(
                mtg.meeting_id, round=round_no, phase=phase, speaker_id=None,
                speaker_name="用户", kind="user_intervention", content=item["content"])
            existing[item["content"]] = turn_id
        pairs.append((item["id"], turn_id))
    for item_id, turn_id in pairs:
        await emit(mtg.run_id, "meeting_intervention_injected", mtg.node_id,
                   {"meeting_id": mtg.meeting_id, "intervention_id": item_id,
                    "turn_id": turn_id})
    # 评审、需求确认会议没有主持人：由主席代为回应；两者都没有时才不回应
    responder = (next(iter(mtg.participants("facilitator")), None)
                 or next(iter(mtg.participants("chair")), None))
    if responder is not None:
        text = "\n".join(f"- {item['content']}" for item in queued)
        from app.meeting import render  # 延迟导入：避免与 render → rules 的导入顺序纠缠

        charter = render.charter_segments(mtg.meeting().get("charter") or {},
                                          input_budget=meeting_input_budget(mtg))
        ledger = render.ledger_segment(store.list_decision_points(mtg.meeting_id),
                                       round_no=mtg.meeting_round())
        # 认领式复用：回应落盘后被杀，重入按同一批插话的键找回这条回应，不再重复发言
        batch = ",".join(str(item["id"]) for item in sorted(queued, key=lambda i: i["id"]))
        await reuse_or_speak(
            mtg, f"intervention_ack:{batch}",
            participant=responder, kind="intervention_ack", turn_kind="facilitator_note",
            charter=charter,
            segments=[ledger, Segment("append", f"## 用户在会议进行中插话\n{text}",
                                      name="插话")],
            instruction="逐条回应用户的插话：你理解它要求什么，接下来怎么安排。只写一段话。",
            drain=False)
    for item_id, turn_id in pairs:
        store.attach_intervention_turn(item_id, turn_id)
    return True
