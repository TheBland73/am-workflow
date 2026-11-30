"""PM 任务分解生成：模型只产出候选任务，校验与编排交给 planner（ORCH-01）。"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

from app.db.base import session_scope
from app.db.models import Plan, PlanSnapshot, PlanTask, PlanTaskVersion
from app.engine import task_versions
from app.engine.plan_bus import plan_bus
from app.engine.plan_compile import compile_plan
from app.engine.planner import extract_sections, normalize_node_key, task_bounds, validate_plan
from app.models.pool import pool
from app.models.types import GenParams, Message, ProviderError

log = logging.getLogger("am-workflow.plan")

SYSTEM_PROMPT = """你是软件开发计划分解器（PM Agent）。输入是一份设计规格，输出一份可被程序校验的任务候选清单。

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown 围栏，不要解释文字。
2. 结构：{"product": string, "summary": string, "tasks": [任务]}
3. 每个任务字段：
   - uid: "T" + 数字，唯一，如 T1；
   - title: 6–40 字，动词开头；
   - description: 20–200 字，写清输入、动作、输出；
   - deps: 依赖的 uid 数组，必须指向本清单内已存在的任务，不能自依赖；
   - design_section: 必须逐字引用设计规格里真实存在的章节标题；
   - acceptance: 1–5 条可测试的验收标准；
   - role: dev/test/design/pm/review/ops 之一；
   - node_key: 该任务归属的通用行为节点，取 dev/review/test/design/ops/pm 之一；
     缺失时按 role 兜底。同一行为节点下的任务组成一个任务集；
   - effort: S/M/L/XL 之一；
   - priority: P0/P1/P2 之一。
4. 任务数量按用户消息里给出的区间执行，覆盖设计规格的主要模块与测试、验收；依赖必须构成有向无环图。
5. 不得把具体产品名写进通用规则；只依据本次设计规格。
"""

REPAIR_PROMPT = """你上一次的输出不是可解析的 JSON 或不符合 schema。
错误：{error}
请只重新输出一个合法 JSON 对象（无围栏、无解释），保持同样的任务内容与字段约束。"""

CONTINUE_PROMPT = """你的输出在长度上限处被截断了。请从截断处继续写，不要重复已经写过的内容，
不要重新开头、不要补 ``` 围栏、不要解释。只输出剩余的 JSON 文本（继续补完未闭合的对象、
后续任务、直到闭合 tasks 数组与最外层对象）。"""

# 输出预算：思考型模型把推理 token 也算进 max_tokens，一个跟正文无关的常量上限会让它
# 「思考到没预算写正文」。所以预算按上下文窗口算，只在窗口不够时才收缩。
_MIN_OUTPUT_TOKENS = 1024
_GENEROUS_OUTPUT_TOKENS = 16384
_INPUT_TOKEN_ESTIMATE = 512

# 输入侧：一次调用能喂多少字规格，同样不能写死。固定 16000 字在 context_window 只有
# 8192 的模型上会直接 400（16000 字约 1.9 万 token），连输入都放不下。所以按窗口的
# 一部分算，超出就按章节分块。
_INPUT_CONTEXT_RATIO = 0.45
_CHARS_PER_TOKEN = 1.2
_MIN_FEED_CHARS = 2000
_MAX_FEED_CHARS = 24000

# 截断后最多续写几次。思考 token 与正文共用一次调用的额度，长任务清单常常一次写不完。
_CONTINUATION_ROUNDS = 2
_CONTINUATION_INPUT = 8000

# 分批生成时每批的任务区间：只按该批覆盖的章节数估，避免某一批把全局额度吃光。
SYSTEM_MIN_PER_BATCH = 3
MAX_TASKS_PER_BATCH = 40
TASKS_PER_SECTION_BATCH = 2


class _Aborted(Exception):
    """计划被删除或已不是 generating：调用方应立即收手，不要再重试。"""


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


def _balanced_objects(text: str) -> list[str]:
    """扫出文本里所有「花括号配平」的顶层 JSON 对象片段。

    不能用 `find("{")` / `rfind("}")`：模型常在正文里写「以下是任务清单 {共 30 条}」，
    或先给一段示例再给正式结果，那样首尾各取一个位置必然切错。这里按引号与转义状态机
    配平，遇到第一个能整体解析的对象就够用了。
    """
    chunks: list[str] = []
    depth = 0
    in_string = False
    escaped = False
    start = -1
    for index, char in enumerate(text):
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
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            if depth:
                depth -= 1
                if depth == 0 and start >= 0:
                    chunks.append(text[start:index + 1])
                    start = -1
    return chunks


def _has_tasks(data: object) -> bool:
    return isinstance(data, dict) and isinstance(data.get("tasks"), list)


def _extract_json(text: str) -> dict:
    """从模型输出里取出 {"tasks": [...]}。

    容忍这三种常见形态，而不是假定「整段就是一个 JSON」：整体就是 JSON；被 Markdown
    围栏包着；前后夹着说明文字、甚至夹着别的花括号片段。全都试不出来才报错，并且把
    「根本没有 JSON 对象」和「有 JSON 但没有 tasks」区分开——这两种错误的修法完全不同。
    """
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("输出中没有 JSON 对象")
    whole = re.sub(r"^```(?:json)?\s*", "", cleaned)
    whole = re.sub(r"\s*```$", "", whole).strip()
    try:
        data = json.loads(whole)
        if _has_tasks(data):
            return data
    except json.JSONDecodeError:
        pass
    saw_object = False
    for chunk in _balanced_objects(cleaned):
        try:
            data = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        saw_object = True
        if _has_tasks(data):
            return data
    if saw_object:
        raise ValueError("JSON 缺少 tasks 数组")
    raise ValueError("输出中没有 JSON 对象")


def _salvage_tasks(text: str) -> list[dict]:
    """从被截断的 JSON 里抢出已经写完的任务对象。

    推理模型的输出被 max_tokens 截断时，最后一条任务往往是半截。整份丢弃等于让一次
    十几秒的调用白跑；按顶层对象逐个解析可以把完整的那些留下，缺的交给人工补。
    续写后文本里可能出现两份同 uid 的任务（模型重头又写了一遍），保留先出现的那份。
    """
    anchor = text.find('"tasks"')
    if anchor < 0:
        return []
    start = text.find("[", anchor)
    if start < 0:
        return []
    depth = 0
    in_string = False
    escaped = False
    obj_start = -1
    items: list[dict] = []
    seen: set[str] = set()
    for index in range(start + 1, len(text)):
        char = text[index]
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
            if depth == 0:
                obj_start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and obj_start >= 0:
                chunk = text[obj_start:index + 1]
                obj_start = -1
                try:
                    parsed = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict) and parsed.get("uid"):
                    uid = str(parsed["uid"])
                    if uid in seen:
                        continue
                    seen.add(uid)
                    items.append(parsed)
        elif char == "]" and depth == 0:
            break
    return items


def _design_brief(design_text: str, limit: int = 16000) -> str:
    """给 PM 的设计要点：章节索引 + 正文。

    长文档不做硬截断：保留开头与结尾，并在中间标注省略字数。编排工作台里最常见的
    失败是「后半章没有任务」——只截头部会让 PM 完全看不到结尾章节。
    """
    sections = extract_sections(design_text)
    index = "\n".join(
        f"{number}. {item['title']}" for number, item in enumerate(sections[:60], start=1)
    ) or "（未识别到章节标题）"
    total = len(design_text)
    if total <= limit:
        body = design_text
        note = f"设计规格正文（全文 {total} 字）"
    else:
        head = int(limit * 0.62)
        tail = limit - head
        omitted = total - limit
        body = (
            design_text[:head]
            + f"\n\n[……中间省略约 {omitted} 字，下方保留结尾章节……]\n\n"
            + design_text[-tail:]
        )
        note = f"设计规格正文（全文 {total} 字，保留开头 {head} 字与结尾 {tail} 字）"
    return (
        f"## 设计章节索引（共 {len(sections)} 个章节，全部需要有任务承接）\n{index}"
        f"\n\n## {note}\n{body}"
    )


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


# ---------------------------------------------------------------- 长规格分块

def _feed_char_limit(model) -> int:
    """一次调用最多喂多少字的规格。

    固定值（比如 16000 字）在小上下文模型上会直接 400：按 1 字≈1.2 token 算，16000 字
    就要近 2 万 token，context_window 只有 8192 的模型连输入都放不下。所以按模型自己的
    窗口算，只把上半场留给输入，下半场留给输出。
    """
    context = int(getattr(model, "context_window", 0) or 32768)
    tokens = int(context * _INPUT_CONTEXT_RATIO)
    return max(_MIN_FEED_CHARS, min(int(tokens * _CHARS_PER_TOKEN), _MAX_FEED_CHARS))


def _section_spans(design_text: str) -> list[tuple[int, int, str]]:
    """按 Markdown 标题切出 (起始偏移, 结束偏移, 标题)。

    用偏移而不是再解析一次正文：章节正文里可能有代码块与多级标题，重新拼会改内容。
    """
    matches = list(re.finditer(r"(?m)^(#{1,6})[ \t]+(.+?)[ \t]*$", design_text or ""))
    if not matches:
        return []
    spans: list[tuple[int, int, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(design_text)
        spans.append((match.start(), end, match.group(2).strip()))
    return spans


def _hard_split(text: str, limit: int) -> list[str]:
    """单章就超过预算时按段落切开；没有段落就按字数切，绝不丢内容。"""
    if len(text) <= limit:
        return [text]
    parts = re.split(r"(?m)^[ \t]*$", text)
    chunks: list[str] = []
    buffer = ""
    for part in parts:
        candidate = (buffer + "\n\n" + part) if buffer else part
        if len(candidate) <= limit:
            buffer = candidate
            continue
        if buffer:
            chunks.append(buffer)
        buffer = part
        while len(buffer) > limit:
            chunks.append(buffer[:limit])
            buffer = buffer[limit:]
    if buffer:
        chunks.append(buffer)
    return [chunk for chunk in chunks if chunk.strip()]


def _design_chunks(design_text: str, limit: int) -> list[str]:
    """把长规格切成若干段，每段自成一次调用的输入。

    切分只发生在章节边界，且每段都带着全局章节索引——模型看得到「全文有哪些章节」，
    从而知道哪些章节不属于本批、不必强塞任务。这比「保留开头和结尾、丢掉中间」诚实：
    丢掉的中间章节永远不会有任务。
    """
    spans = _section_spans(design_text)
    if not spans:
        return _hard_split(design_text, limit)
    prefix = design_text[:spans[0][0]].strip()
    pieces: list[tuple[str, str]] = []
    if prefix:
        pieces.append(("", prefix))
    for start, end, title in spans:
        body = design_text[start:end]
        for piece in _hard_split(body, limit):
            pieces.append((title, piece))
    chunks: list[str] = []
    buffer = ""
    for _title, piece in pieces:
        candidate = (buffer + "\n\n" + piece) if buffer else piece
        if len(candidate) <= limit:
            buffer = candidate
            continue
        if buffer:
            chunks.append(buffer)
        buffer = piece
    if buffer:
        chunks.append(buffer)
    return [chunk for chunk in chunks if chunk.strip()]


def _count_line(lower: int, upper: int, section_count: int, scope: str = "") -> str:
    """把任务数量区间写成给模型看的一行——区间随规格规模变化，不写死 8–40。"""
    where = f"本批 {section_count} 个章节" if scope else f"本文档共 {section_count} 个章节"
    return f"任务数量要求：{lower}–{upper} 条（{where}）。"


def _chunk_prompt(product: str, chunk: str, index: int, total: int,
                  design_text: str) -> str:
    sections = extract_sections(design_text)
    chunk_sections = extract_sections(chunk)
    # 每批按自己覆盖的章节数给区间：让某一批为 3 个章节产出 40 条任务，
    # 合并后总数会越过整份计划的区间，白跑一趟。
    batch_count = len(chunk_sections)
    lower = min(SYSTEM_MIN_PER_BATCH, max(1, batch_count))
    upper = min(MAX_TASKS_PER_BATCH, max(lower, batch_count * TASKS_PER_SECTION_BATCH))
    listing = "\n".join(
        f"{number}. {item['title']}" for number, item in enumerate(sections[:80], start=1)
    ) or "（未识别到章节标题）"
    return (
        f"产品：{product}\n\n"
        f"## 全文章节索引（共 {len(sections)} 个章节）\n{listing}\n\n"
        f"## 本批范围：第 {index}/{total} 批\n"
        f"本次只提供设计规格的一部分，只为这部分里出现的章节产出任务。"
        f"不要为索引里其他章节凭空编造任务；本批 uid 从 T1 起编号即可，系统会统一重编号；"
        f"deps 只能引用本批内出现过的 uid。\n\n"
        f"{_count_line(lower, upper, batch_count, scope='batch')}\n"
    ) + (
        f"\n## 设计规格正文（第 {index}/{total} 批）\n{chunk}"
    )


def _merge_batches(batches: list[list[dict]]) -> tuple[list[dict], int]:
    """多批任务合并：重编号、修依赖、去重。

    uid 在各批里都从 T1 起，直接拼会撞号；deps 也可能指向别的批。做法是按批顺序重编号，
    同批内的依赖跟着改号，指向批外的一律丢弃（保留会变成悬空依赖，校验必然失败）。
    """
    merged: list[dict] = []
    dropped_deps = 0
    counter = 0
    seen_titles: set[str] = set()
    for batch in batches:
        mapping: dict[str, str] = {}
        for task in batch:
            old = str(task.get("uid") or "")
            if old and old not in mapping:
                counter += 1
                mapping[old] = f"T{counter}"
        for task in batch:
            title = re.sub(r"\s+", "", str(task.get("title") or ""))
            if title and title in seen_titles:
                continue
            if title:
                seen_titles.add(title)
            item = dict(task)
            item["uid"] = mapping.get(str(task.get("uid") or ""), f"T{counter + 1}")
            deps: list[str] = []
            for dep in task.get("deps") or []:
                key = str(dep)
                if key not in mapping:
                    dropped_deps += 1
                    continue
                target = mapping[key]
                if target == item["uid"]:
                    # 重编号后指向自己：自依赖会让 DAG 校验直接失败
                    dropped_deps += 1
                    continue
                deps.append(target)
            item["deps"] = deps
            merged.append(item)
    # 上面的兜底 f"T{counter + 1}" 理论上不会命中；命中说明 uid 缺失，仍要保证唯一
    used: dict[str, int] = {}
    for index, item in enumerate(merged, start=1):
        uid = str(item.get("uid") or "")
        if not uid or uid in used:
            item["uid"] = f"T{counter + index}"
        used[str(item["uid"])] = index
    return merged, dropped_deps


def _diag(message: str, result: _CallResult) -> ValueError:
    """把诊断字段挂在异常上带出去。

    上层只需要一句人话做错误文案，但排查必须看到 finish_reason / 推理 token / 预算。
    用属性而不是自定义异常类：调用方仍按 ValueError 处理，不必改契约。
    """
    exc = ValueError(message)
    exc.result = result  # type: ignore[attr-defined]
    return exc


def _meta(model, result: _CallResult | None) -> dict:
    result = result or _CallResult()
    return {
        "finish_reason": result.finish_reason,
        "reasoning_tokens": result.reasoning_tokens,
        "output_tokens": result.output_tokens,
        "budget": result.budget,
        "model": getattr(model, "model_name", ""),
    }


async def _generate_tasks(plan_id: str, adapter, model, product: str,
                          design_text: str) -> tuple[dict, list[dict], list[str]]:
    """产出 {"tasks": [...]}：短规格一次到位，长规格分块生成后合并。

    返回 (数据, 告警, 原始输出片段)。分块里任何一批失败都不拖垮整体：记一条告警、跳过该批，
    剩下的照样出计划——少几个任务比整份作废有用得多。
    """
    limit = _feed_char_limit(model)
    warnings: list[dict] = []
    raw_parts: list[str] = []
    if len(design_text) <= limit:
        lower, upper = task_bounds(len(extract_sections(design_text)))
        messages = [
            Message(role="system", content=SYSTEM_PROMPT),
            Message(role="user",
                    content=f"产品：{product}\n\n"
                            f"{_count_line(lower, upper, len(extract_sections(design_text)))}\n\n"
                            f"{_design_brief(design_text, limit=limit)}"),
        ]
        result = await _complete_text(plan_id, adapter, model, messages)
        raw_parts.append(result.text)
        text = result.text
        if not text.strip():
            raise _diag(_explain_empty(result, model), result)
        try:
            return _extract_json(text), warnings, raw_parts
        except ValueError as exc:
            rescued = _salvage_tasks(text)
            if rescued:
                log.warning("plan %s 输出被截断，抢救出 %d 个任务", plan_id, len(rescued))
                warnings.append(_truncated_warning(len(rescued)))
                return (
                    {"tasks": rescued, "product": product,
                     "summary": f"输出被截断，已从断点恢复 {len(rescued)} 个任务"},
                    warnings, raw_parts,
                )
            await plan_bus.publish(plan_id, "plan_token", {"text": "\n[校验失败，尝试修复一次]\n"})
            repair = list(messages)
            if text.strip():
                # 上一轮正文为空时不要塞空 assistant 消息：部分供应商会直接 400。
                repair.append(Message(role="assistant", content=text[:8000]))
            repair.append(Message(role="user",
                                  content=REPAIR_PROMPT.format(error=str(exc)[:500])))
            fixed = await _generate_text(plan_id, adapter, model, repair)
            raw_parts.append(fixed.text)
            if not fixed.text.strip():
                raise _diag(_explain_empty(fixed, model), fixed)
            try:
                return _extract_json(fixed.text), warnings, raw_parts
            except ValueError as second:
                raise _diag(
                    f"PM 输出解析失败：{exc}；修复一次仍未通过：{second}", fixed
                ) from second

    chunks = _design_chunks(design_text, limit)
    log.info("plan %s 规格 %d 字超过单批上限 %d 字，分 %d 批生成",
             plan_id, len(design_text), limit, len(chunks))
    await plan_bus.publish(
        plan_id, "plan_token",
        {"text": f"\n[规格较长，分 {len(chunks)} 批生成任务]\n"},
    )
    batches: list[list[dict]] = []
    failed: list[str] = []
    last: _CallResult | None = None
    for index, chunk in enumerate(chunks, start=1):
        messages = [
            Message(role="system", content=SYSTEM_PROMPT),
            Message(role="user",
                    content=_chunk_prompt(product, chunk, index, len(chunks), design_text)),
        ]
        try:
            result = await _complete_text(plan_id, adapter, model, messages)
        except _Aborted:
            raise
        except Exception as exc:  # 单批失败不该拖垮整份计划
            log.warning("plan %s 第 %d/%d 批生成失败：%s", plan_id, index, len(chunks), exc)
            failed.append(f"第 {index} 批：{exc}")
            continue
        last = result
        raw_parts.append(result.text)
        try:
            data = _extract_json(result.text)
            tasks = data.get("tasks") or []
        except ValueError:
            tasks = _salvage_tasks(result.text)
            if tasks:
                warnings.append(_truncated_warning(len(tasks), f"第 {index} 批"))
        if tasks:
            batches.append(tasks)
        else:
            failed.append(f"第 {index} 批：没有产出可解析的任务")
    if not batches:
        detail = "；".join(failed[:3]) if failed else "没有产出任何任务"
        raise _diag(
            f"分 {len(chunks)} 批生成后仍没有可解析的任务（{detail}）",
            last or _CallResult(),
        )
    tasks, dropped = _merge_batches(batches)
    if failed:
        warnings.append({
            "code": "partial_batches",
            "message": f"{len(failed)}/{len(chunks)} 批生成失败，任务清单可能不完整："
                       + "；".join(failed[:3]),
            "fix": "检查该模型的输出上限与超时后重新生成。",
        })
    if dropped:
        warnings.append({
            "code": "dropped_deps",
            "message": f"合并分批结果时丢弃了 {dropped} 条跨批依赖（指向其他批次的任务）。",
            "fix": "任务拆分过细或存在跨模块强依赖，重新生成时建议缩小规格范围。",
        })
    return (
        {"tasks": tasks, "product": product,
         "summary": f"分 {len(chunks)} 批生成并按章节合并"},
        warnings, raw_parts,
    )


def _truncated_warning(count: int, scope: str = "") -> dict:
    prefix = f"{scope}输出被截断" if scope else "模型输出被截断"
    return {
        "code": "truncated_output",
        "message": f"{prefix}，已从断点恢复 {count} 个任务，可能缺少后续任务",
        "fix": "提高该模型的最大输出 token，或改用非思考型模型后重新生成。",
    }


async def generate_plan(plan_id: str) -> None:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None or plan.status != "generating":
            return
        design_text = plan.design_text or ""
        product = plan.product_name or "未命名产品"

    model = pool.pick_role_model("pm") or pool.pick_role_model("task_breaker")
    if model is None:
        await _fail(plan_id, "没有可用模型：请先在供应商与模型中配置并启用一个模型。")
        return
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            return
        plan.model_id = model.id
    adapter = pool.adapter_for(model)
    text = ""
    try:
        data, warnings, raw_parts = await _generate_tasks(
            plan_id, adapter, model, product, design_text
        )
        text = "\n\n".join(part for part in raw_parts if part)[:200000]
    except _Aborted:
        log.info("plan %s 已不是 generating，放弃本次生成", plan_id)
        return
    except ProviderError as exc:
        await _fail(plan_id, f"PM 调用失败：{exc}", raw_text=text,
                    meta=_meta(model, getattr(exc, "result", None)))
        return
    except Exception as exc:
        await _fail(plan_id, str(exc), raw_text=text,
                    meta=_meta(model, getattr(exc, "result", None)))
        return

    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None or plan.status != "generating":
            return
        plan.raw_output = text[:200000]
        plan.sections_json = extract_sections(design_text)
        result = validate_plan(data.get("tasks") or [], design_text)
        result["warnings"] = list(result.get("warnings") or []) + warnings
        # 用校验后的任务覆盖计划任务（无效也保留，便于人工修正）
        s.query(PlanTask).filter(PlanTask.plan_id == plan_id).delete()
        s.query(PlanTaskVersion).filter(PlanTaskVersion.plan_id == plan_id).delete()
        snapshot = result.get("snapshot")
        tasks = result.get("tasks") or []
        created: list[PlanTask] = []
        for index, task in enumerate(tasks):
            row = PlanTask(
                plan_id=plan_id,
                task_uid=task.get("task_uid") or f"T{index + 1}",
                title=task.get("title") or "",
                description=task.get("description") or "",
                deps_json=task.get("deps") or [],
                design_section=task.get("design_section"),
                acceptance_json=task.get("acceptance") or [],
                role_key=task.get("role_key") or "dev",
                node_key=normalize_node_key(
                    task.get("node_key"), task.get("role_key") or "dev"
                ),
                effort=task.get("effort") or "M",
                priority=task.get("priority") or "P1",
                order_index=index,
            )
            s.add(row)
            created.append(row)
        # 生成出来的任务以 v1 起档，之后人工编辑会逐版累积
        s.flush()
        for row in created:
            task_versions.record(s, row, created_by="generate", note="计划生成")
        last = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .first()
        )
        version = (last.version + 1) if last else 1
        if snapshot:
            s.query(PlanSnapshot).filter(
                PlanSnapshot.plan_id == plan_id, PlanSnapshot.is_valid.is_(True)
            ).update({PlanSnapshot.is_valid: False})
            s.add(
                PlanSnapshot(
                    plan_id=plan_id, version=version, tasks_json=tasks,
                    dag_json=snapshot["dag"], waves_json=snapshot["waves"],
                    critical_path_json=snapshot["critical_path"],
                    metrics_json=snapshot["metrics"],
                    coverage_json=snapshot.get("coverage") or {},
                    validation_json={
                        "ok": True,
                        "errors": [],
                        "warnings": result.get("warnings") or [],
                    },
                    is_valid=True,
                )
            )
            plan.status = "valid"
            plan.error = None
        else:
            s.add(
                PlanSnapshot(
                    plan_id=plan_id, version=version, tasks_json=tasks,
                    dag_json={}, waves_json={}, critical_path_json=[], metrics_json={},
                    coverage_json={},
                    validation_json={"ok": False, "errors": result["errors"], "warnings": []},
                    is_valid=False,
                )
            )
            plan.status = "invalid"
            plan.error = result["errors"][0]["message"] if result["errors"] else "校验未通过"
        payload = {
            "plan_id": plan_id,
            "status": plan.status,
            "version": version,
            "metrics": snapshot["metrics"] if snapshot else {},
            "errors": result["errors"],
        }
    # 任务与快照已落库：顺手把节点图编译出来，画布一打开就是并行的
    _compile_graph(plan_id)
    await plan_bus.publish(plan_id, "plan_generated", payload)


def _compile_graph(plan_id: str) -> None:
    """生成成功后的图编译，best-effort：编译失败不能影响计划本身可用。"""
    try:
        with session_scope() as session:
            plan = session.get(Plan, plan_id)
            if plan is None:
                return
            compile_plan(session, plan, force=False, layout=True)
    except Exception as exc:  # noqa: BLE001 - 图只是增强，失败只记日志
        log.warning("plan graph compile failed for %s: %s", plan_id, exc)


async def _fail(plan_id: str, message: str, *, raw_text: str = "",
                meta: dict | None = None) -> None:
    """失败收尾。raw_text 一定要落库：没有原始输出，界面上只剩一句解析错误，无从排查。"""
    detail = message
    if meta:
        fields = "、".join(f"{key}={value}" for key, value in meta.items() if value not in (None, ""))
        if fields:
            detail = f"{message}（{fields}）"
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            return
        if plan.status == "generating":
            plan.status = "failed"
        plan.error = detail[:2000]
        if raw_text:
            plan.raw_output = raw_text[:200000]
    await plan_bus.publish(plan_id, "plan_failed", {"plan_id": plan_id, "error": detail})
    log.warning("plan %s failed: %s", plan_id, detail)


__all__ = ["generate_plan", "SYSTEM_PROMPT", "ProviderError"]
