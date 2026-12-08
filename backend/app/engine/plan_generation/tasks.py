"""PM 任务生成与结果告警：从 plan_generation 拆出的子模块。"""
from __future__ import annotations

import logging

from app.engine.plan_bus import plan_bus
from app.engine.planner import extract_sections, task_bounds
from app.llm.types import Message

from .chunking import (
    _chunk_prompt,
    _count_line,
    _design_brief,
    _design_chunks,
    _feed_char_limit,
    _merge_batches,
)
from .errors import _AbortedError
from .json_parse import _extract_json, _salvage_tasks
from .llm_calls import _CallResult, _complete_text, _diag, _explain_empty, _generate_text
from .prompts import REPAIR_PROMPT, SYSTEM_PROMPT

log = logging.getLogger("am-workflow.plan")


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
                raise _diag(_explain_empty(fixed, model), fixed) from exc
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
        except _AbortedError:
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
