"""角色发言：拼装上下文 → 调模型 → 落盘 → 推事件。

会议里的每一次模型调用都走 speak()。上下文按 冻结 → 追加 → 尾部 排好交给装配器，
调用标识追加在最后。模型调用复用工具循环 run_agent（单步、无工具），从而沿用它的
流式输出、用量记账与预算扣减。

一次调用发出去的内容，顺序固定（详设 §7.7、§10.1）：
系统提示（全体共用）→ 会议章程（全体相同）→ 角色人设 → 账本快照（本轮不变）→
本轮的逐字发言（只追加）→ 尾部指令。前面的段在两次调用之间逐字节不变，前缀缓存才能命中。
"""
from __future__ import annotations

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

Validator = Callable[[dict], list[str]]


class CallOutputError(RuntimeError):
    """模型的输出不符合要求的结构。

    unparsable 为真表示连 JSON 都没解析出来（可以按格式重发一次补救）；
    为假表示 JSON 合法但内容不合要求（属于协议层判断，交给上层处理）。
    """

    def __init__(self, message: str, *, unparsable: bool = False) -> None:
        super().__init__(message)
        self.unparsable = unparsable


JSON_REPAIR_INSTRUCTION = (
    "你上一次的输出不是符合要求的 JSON。请只重新输出一个 JSON 对象："
    "不要解释、不要 Markdown 围栏、不要任何前后缀文字，字段与示例完全一致。")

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
            result = await run_agent(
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
            await emit(mtg.run_id, "node_log", mtg.node_id, {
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


def _repair_prompt(instruction: str, problem: BaseException) -> str:
    """补发时的纠正指令：把这一步要求的写法原文再贴一次，模型才改得动。

    只喊「按格式重发」不够——模型常常是没看到示例（例如「格式同上」指向的示例已被
    上下文过滤），看不到示例就会原样再错一遍。
    """
    lines = [JSON_REPAIR_INSTRUCTION]
    shape = str(instruction or "").strip()
    if shape:
        lines.append(f"这一步要求的写法（照它输出，字段一个都不能少）：\n{shape}")
    lines.append(f"上一次的问题：{problem}")
    return "\n".join(lines)


def parse_structured(content: str, validator: Validator | None = None) -> dict:
    data = _extract_json(strip_outer_fence(content))
    if data is None:
        raise CallOutputError("模型没有返回合法的 JSON 对象", unparsable=True)
    issues = validator(data) if validator else []
    if issues:
        raise CallOutputError("；".join(issues))
    return data


def meeting_input_budget(mtg: MeetingSession, default: int = 32_000) -> int:
    """这场会议里最小的可用输入预算：章程按它截，保证每个参会者都装得下同一份章程。"""
    budgets: list[int] = []
    for participant in mtg.participants():
        try:
            model = _model_for(participant)
        except NodeFailureError:
            continue
        budgets.append(ContextBudget(model.context_window, model.max_output_tokens).input_budget)
    return min(budgets) if budgets else default


def _model_for(participant: dict):
    """先取参会者绑定的模型，再取角色默认模型，再退到主持人的模型。"""
    model = None
    if participant.get("model_id"):
        try:
            model = pool.load_model(int(participant["model_id"]))
        except ProviderError:
            model = None
    if model is None and participant.get("role_key"):
        model = pool.pick_role_model(participant["role_key"])
    if model is None:
        model = pool.pick_role_model("facilitator")
    if model is None:
        raise NodeFailureError(
            "尚未配置可用模型：请先在「设置 → 供应商」添加供应商与模型并测试连接", fatal=True)
    return model


def _phase(mtg: MeetingSession) -> str:
    return store.get_meeting(mtg.meeting_id)["phase"]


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
    result = await run_agent(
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
            await emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "info", "message": f"压缩上下文：第 {index}{done} 块"})

        try:
            compacted, before, after = await compact_messages(
                base, summarize=lambda text: _summarize_exchanges(mtg, model, text),
                input_budget=max(1, input_budget - fixed - tail_reserve), policy=policy,
                chunk_tokens=chunk_tokens,
                stats=stats, on_progress=report_progress)
        except BudgetExceededError:
            raise
        except Exception as exc:
            await emit(mtg.run_id, "node_log", mtg.node_id, {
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
            await emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "warn", "message": f"压缩留痕失败（摘要照用）：{exc}"[:300]})
        # 摘要段不参与常规缩段：它是视图里早期内容的唯一载体，被静默截短就是内容丢失
        return ([s for s in segments if s.kind == "frozen"]
                + [Segment("append", SUMMARY_PREFIX + summary, name="交锋摘要",
                           shrinkable=False)]
                + kept + previous)


THINK_HEARTBEAT_S = 2.0


async def _thinking(mtg: MeetingSession, participant: dict, *, kind: str,
                    turn_kind: str, since: float) -> None:
    """模型在想的时候每两秒报一次心跳：前端据此显示「谁、哪一步、已经想了几秒」。"""
    base = {
        "meeting_id": mtg.meeting_id, "speaker": participant["display_name"],
        "speaker_id": participant["id"], "call": kind, "turn_kind": turn_kind,
        "phase": _phase(mtg), "round": int(mtg.round_no() or 1),
    }
    try:
        while True:
            await asyncio.sleep(THINK_HEARTBEAT_S)
            await emit(mtg.run_id, "meeting_thinking", mtg.node_id, {
                **base, "elapsed_s": round(time.monotonic() - since, 1)})
    except asyncio.CancelledError:
        return
    except Exception:            # 心跳失败不该拖累这通发言
        return


async def _record_error_turn(mtg: MeetingSession, speaker_name: str, *, kind: str,
                            model, error: BaseException) -> int | None:
    """把一次模型调用失败落成一条 kind="error" 的发言，并推一条 meeting_error 事件。

    供应商连不上时整场会议一个字都写不出来，前端只会反复轮询空结果——看起来就是「卡住」。
    把它落成一条真实发言，会议页才有东西可显示（谁、哪一步、哪个模型、什么原因），
    人也不用去翻日志猜。同一原因的连续重试只留一条，避免页面被同样的红条刷满。
    """
    text = str(error) or error.__class__.__name__
    text = text[:2000]
    previous = store.last_turn(mtg.meeting_id)
    if previous and previous["kind"] == "error" and previous["content"] == text:
        return None
    turn_id = store.add_turn(
        mtg.meeting_id, round=mtg.round_no() or 1, phase=_phase(mtg), speaker_id=None,
        speaker_name=speaker_name or "系统", kind="error", content=text,
        model_id=getattr(model, "id", None))
    provider = getattr(model, "provider", None)
    await emit(mtg.run_id, "meeting_error", mtg.node_id, {
        "meeting_id": mtg.meeting_id, "turn_id": turn_id,
        "seq": store.turn_seq(mtg.meeting_id, turn_id),
        "speaker": speaker_name, "call": kind, "error": text[:500],
        "model": getattr(model, "model_name", None),
        "provider": getattr(provider, "name", None),
        "base_url": getattr(provider, "base_url", None),
    })
    return turn_id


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
