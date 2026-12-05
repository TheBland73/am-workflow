"""供应商停止原因的归一判定：这次输出是不是「撞到长度上限」。

三家协议对「输出被拦腰截断」的说法不一样：OpenAI 说 length、Anthropic 说 max_tokens、
Gemini 说 MAX_TOKENS，还有的网关写 token_limit / max_output_tokens。只认 "length"
会让非 OpenAI 供应商的截断完全不可见，续写一次都不会触发。

放在 llm 层而不是某个业务模块里：计划生成与会议发言都要用同一份判定，
两处各抄一份集合迟早会漂移（改了一边、另一边照旧漏判）。
"""
from __future__ import annotations

#: 各协议 / 网关表示「达到长度上限」的停止原因（已归一为小写、连字符换下划线）。
LENGTH_STOPS: frozenset[str] = frozenset({
    "length", "max_tokens", "max_output_tokens", "token_limit", "model_length", "max_content",
})


def is_length_stop(reason: str) -> bool:
    """停止原因是否表示「输出被长度上限截断」；空值按未截断处理。"""
    return str(reason or "").strip().lower().replace("-", "_") in LENGTH_STOPS
