"""长规格分块与多批合并：从 plan_generation 拆出的子模块。"""
from __future__ import annotations

import logging
import re

from app.engine.planner import extract_sections

from .prompts import (
    MAX_TASKS_PER_BATCH,
    SYSTEM_MIN_PER_BATCH,
    TASKS_PER_SECTION_BATCH,
    _CHARS_PER_TOKEN,
    _INPUT_CONTEXT_RATIO,
    _MAX_FEED_CHARS,
    _MIN_FEED_CHARS,
)

log = logging.getLogger("am-workflow.plan")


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
