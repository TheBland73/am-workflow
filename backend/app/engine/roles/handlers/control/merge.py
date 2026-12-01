"""多路产出合并。"""

from __future__ import annotations

import json
from typing import Any

from app.engine.roles.spec import RoleContext, RoleResult

from .values import (
    _equal,
    _safe_json,
    _text,
    _truncate,
)


def _payload_text(item: Any) -> str:
    """把一路输入归一成文本：优先 text → payload → value，其余按 JSON 展开。"""
    if isinstance(item, dict):
        for key in ("text", "payload", "value", "result"):
            if key in item and item[key] is not None:
                return _text(item[key])
        return _text({key: value for key, value in item.items() if key != "source"})
    return _text(item)

def _payload_fields(item: Any) -> dict | None:
    """尽力从一路输入里取出结构化字段，用于 union_fields。"""
    if isinstance(item, dict):
        for key in ("fields", "data", "payload", "value"):
            inner = item.get(key)
            if isinstance(inner, dict):
                return dict(inner)
        rest = {key: value for key, value in item.items() if key not in ("source", "text")}
        if rest:
            return rest
        return None
    if isinstance(item, str):
        text = item.strip()
        if text.startswith("{") and text.endswith("}"):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                return None
            return dict(parsed) if isinstance(parsed, dict) else None
    return None

async def merger_handler(rc: RoleContext) -> RoleResult:
    """把多路产出合成一份：concat / dedupe / union_fields / vote。

    与 ``join`` 的区别：join 只判闸，merger 一定产出 ``details["merged"]``——
    它是会改数据的（去重、取并集、投票），冲突字段必须留下清单。
    """
    raw = rc.cfg("inputs")
    if raw is None:
        raw = rc.cfg("payloads")
    if isinstance(raw, dict):
        rows: list[Any] = [raw]
    elif isinstance(raw, (list, tuple)):
        rows = list(raw)
    else:
        rows = []

    if not rows:
        return RoleResult(
            verdict="fail",
            summary="合并没有输入（inputs / payloads 为空）",
            blocking=1,
            details={"strategy": rc.cfg("strategy")},
        )

    sources: list[str] = []
    texts: list[str] = []
    for index, item in enumerate(rows, start=1):
        source = ""
        if isinstance(item, dict):
            source = str(item.get("source") or item.get("from") or "").strip()
        sources.append(source or f"#{index}")
        texts.append(_payload_text(item))

    strategy = str(rc.cfg("strategy") or "concat").strip().lower()
    conflicts: list[dict[str, Any]] = []
    degraded = ""

    if strategy == "concat":
        merged: Any = "\n---\n".join(text for text in texts if text.strip())
    elif strategy == "dedupe":
        seen_lines: set[str] = set()
        kept_lines: list[str] = []
        for text in texts:
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped in seen_lines:
                    continue
                seen_lines.add(stripped)
                kept_lines.append(stripped)
        merged = "\n".join(kept_lines)
    elif strategy == "union_fields":
        union: dict[str, Any] = {}
        merged_any = False
        for item in rows:
            fields = _payload_fields(item)
            if not fields:
                continue
            merged_any = True
            for key, value in fields.items():
                name = str(key)
                if name not in union:
                    union[name] = value
                elif not _equal(union[name], value):
                    conflicts.append({"field": name, "kept": _safe_json(union[name]),
                                      "dropped": _safe_json(value)})
        if merged_any:
            merged = json.dumps(union, ensure_ascii=False, indent=2, default=str)
        else:
            merged = "\n---\n".join(text for text in texts if text.strip())
            degraded = "union_fields 的输入不是结构化字段，已退回文本拼接"
    elif strategy == "vote":
        tally: dict[str, int] = {}
        order: list[str] = []
        for text in texts:
            key = text.strip()
            if not key:
                continue
            if key not in tally:
                tally[key] = 0
                order.append(key)
            tally[key] += 1
        if not tally:
            return RoleResult(
                verdict="fail",
                summary="投票合并没有非空输入",
                blocking=1,
                details={"strategy": strategy, "sources": sources},
            )
        # 票数最高优先；平票取先出现的那个，保证结果可复现。
        winner = max(order, key=lambda item: (tally[item], -order.index(item)))
        merged = winner
        dropped = {key: tally[key] for key in order if key != winner}
        conflicts = [
            {"field": "vote", "kept": winner, "dropped": dropped}
        ] if dropped else []
    else:
        return RoleResult(
            verdict="fail",
            summary=f"未知合并策略 {strategy}：只支持 concat / dedupe / union_fields / vote",
            blocking=1,
            details={"strategy": strategy},
        )

    merged_text = _text(merged)
    merged_text, truncated = _truncate(merged_text)
    details: dict[str, Any] = {
        "merged": merged_text,
        "merged_len": len(merged_text),
        "strategy": strategy,
        "sources": sources,
        "input_count": len(rows),
    }
    if truncated:
        details["truncated"] = True
    if conflicts:
        details["conflicts"] = conflicts[:20]
    if degraded:
        details["degraded"] = degraded

    evidences = {
        "merged_from": sources,
        "strategy": strategy,
        "merged_len": len(merged_text),
        "conflicts": len(conflicts),
        "truncated": truncated,
    }
    return RoleResult(
        verdict="pass",
        summary=f"已按 {strategy} 合并 {len(rows)} 路输入（{len(merged_text)} 字）",
        evidences=evidences,
        metrics={"merged_len": float(len(merged_text)), "inputs": float(len(rows))},
        details=details,
    )
