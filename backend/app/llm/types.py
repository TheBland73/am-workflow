"""内部归一结构：Message / ToolCall / ToolResult / StreamEvent（模型接入配置设计 §4、§7）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResult:
    id: str
    output: str
    is_error: bool = False


@dataclass
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None
    # 思考型模型把推理放在 reasoning_content 里，与正文分开；正文可能为空而推理很长。
    reasoning: str = ""
    # 供应商给出的停止原因（stop / length / max_tokens / SAFETY ...）。
    # 非流式适配器也要带出这个值：否则上层看不出「被截断」，只能靠抢救任务数猜。
    stop_reason: str = ""
    # 本次调用的用量；非流式适配器没有 usage 事件，只能挂在消息上带出。
    usage: Usage | None = None


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    # 输入里命中前缀缓存的 token 数；供应商不回报时为 0。
    # cached_tokens 排在 reasoning_tokens 之前：PR16 侧的测试与会议假件按
    # Usage(in, out, cached) 位置传参，main 侧一律用关键字（reasoning_tokens=…），
    # 这个顺序同时兼容两侧调用点。
    cached_tokens: int = 0
    # 思考型模型的推理 token 计入 output_tokens，单列出来才能判断「预算被思考吃掉了」。
    reasoning_tokens: int = 0
    # S18（03 R7）：CLI adapter 不回报 usage 时按字符估算。估算值只进报表，
    # 不参与美元预算的硬门（见 engine/usage.py 的 consume_run_budget）。
    estimated: bool = False

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class GenParams:
    model: str = ""
    temperature: float = 0.4
    max_tokens: int = 4096
    stop: list[str] | None = None
    json_mode: bool = False


@dataclass
class StreamEvent:
    """流式事件：text_delta / reasoning_delta / tool_call_delta / usage / done。

    done 事件携带完整归一 Message，工具调用参数已由适配器拼装完毕，
    编排核无需理解任何协议的线格式。
    """

    kind: Literal["text_delta", "reasoning_delta", "tool_call_delta", "usage", "done"]
    text: str = ""
    tool_name: str = ""
    usage: Usage | None = None
    message: Message | None = None
    finish_reason: str = ""


class ProviderError(RuntimeError):
    """供应商调用失败（已转成可读错误）。"""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code
