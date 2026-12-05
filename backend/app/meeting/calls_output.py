"""模型结构化解剖：JSON 解析、校验与"按格式重发"的纠正话术。

从 `calls.py` 拆出（行为零变化）：这里只做纯函数，不碰会议状态、不发事件，
因此可以在任何层安全复用（`calls.speak` 与补发路径都调它）。
"""
from __future__ import annotations

from collections.abc import Callable

from app.artifacts.store import strip_outer_fence
from app.engine.agent_loop import _extract_json

Validator = Callable[[dict], list[str]]


def _facade():
    """取门面模块 `calls` 本身：`run_agent` / `emit` / `compact_messages` / `_model_for`
    一律经它解析。

    这几个名字是**可打桩的**（tests/test_meeting_calls.py、tests/test_meeting_truncation.py
    用 ``monkeypatch.setattr(calls, "run_agent", ...)`` 换掉它们）。拆分后若在子模块里直接
    绑定名字，补丁就只改门面的属性，子模块照旧用原来的对象，行为与拆分前不一致。
    """
    from app.meeting import calls as module

    return module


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
