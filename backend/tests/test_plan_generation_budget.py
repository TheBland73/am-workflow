"""PM 任务分解的生成层：输出预算、思考 token、截断抢救、失败留证。

这一批用例来自一次真实故障：思考型模型把 max_tokens 全用在 reasoning_content 上，
正文 0 字，而适配器又丢掉了 reasoning，界面只看到「输出中没有 JSON 对象」。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine import plan_generation as plan_generation_mod
from app.llm.types import Message, ProviderError, StreamEvent, Usage

GOOD = (
    '{"product":"天气","summary":"s","tasks":['
    '{"uid":"T1","title":"a"},{"uid":"T2","title":"b"}]}'
)


class _Model:
    """按真实 deepseek-flash 的登记值构造。"""

    model_name = "fake-reasoner"
    display_name = "假思考模型"
    max_output_tokens = 8192
    context_window = 65536
    cap_json = True
    provider = 1


class _NoJsonModel(_Model):
    cap_json = False


class _ScriptedAdapter:
    def __init__(self, script):
        self.script = list(script)
        self.calls: list[dict] = []

    async def stream(self, messages, tools, params):
        self.calls.append({"max_tokens": params.max_tokens, "json_mode": params.json_mode})
        if not self.script:
            raise AssertionError("脚本用尽：重试次数超出预期")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        text, reasoning, finish, reasoning_tokens = step
        if reasoning:
            yield StreamEvent(kind="reasoning_delta", text=reasoning)
        if text:
            yield StreamEvent(kind="text_delta", text=text)
        yield StreamEvent(
            kind="usage",
            usage=Usage(input_tokens=5000, output_tokens=3000, reasoning_tokens=reasoning_tokens),
        )
        yield StreamEvent(
            kind="done",
            message=Message(role="assistant", content=text, reasoning=reasoning),
            finish_reason=finish,
        )


class _Pool:
    def __init__(self, adapter):
        self.adapter = adapter

    async def slot(self, provider):
        return asyncio.Semaphore(1)


@pytest.fixture(autouse=True)
def _fake_env(monkeypatch):
    monkeypatch.setattr(plan_generation_mod, "_plan_alive", lambda plan_id: True)
    monkeypatch.setattr(plan_generation_mod.plan_bus, "publish", _noop_publish)


async def _noop_publish(*args, **kwargs):
    return None


def _messages(chars: int = 8000) -> list[Message]:
    return [Message(role="system", content="s" * 100),
            Message(role="user", content="u" * chars)]


def _run(monkeypatch, script, model=None, chars: int = 8000) -> tuple[plan_generation_mod._CallResult, list]:
    adapter = _ScriptedAdapter(script)
    monkeypatch.setattr(plan_generation_mod, "pool", _Pool(adapter))
    model = model or _Model()
    result = asyncio.run(plan_generation_mod._generate_text("plan-x", adapter, model, _messages(chars)))
    return result, adapter.calls


# ---------------------------------------------------------------- 输出预算

def test_budget_covers_reasoning_then_falls_back_to_registered_cap():
    """思考型模型的预算必须大于登记的输出上限，并把登记值留作兜底。"""
    budgets = plan_generation_mod._output_budgets(_Model(), _messages())
    assert budgets[0] > _Model.max_output_tokens
    assert budgets[-1] == _Model.max_output_tokens


def test_budget_shrinks_with_context_window():
    """窗口小时不能狮子大开口：预算要按剩余空间收缩。"""

    class Tight(_Model):
        context_window = 8192

    messages = _messages()
    room = 8192 - plan_generation_mod._estimate_input_tokens(messages) - 512
    budgets = plan_generation_mod._output_budgets(Tight(), messages)
    assert budgets == [room]
    assert room < _Model.max_output_tokens


def test_attempt_plan_puts_json_mode_variants_last_and_unique():
    attempts = plan_generation_mod._attempt_plan(_Model(), _messages())
    assert attempts[0][1] is True
    assert attempts[-1][1] is False
    assert len({item for item in attempts}) == len(attempts)
    assert [item for item in attempts if not item[1]] == sorted(
        [item for item in attempts if not item[1]], reverse=True
    )


def test_attempt_plan_skips_json_variant_when_model_lacks_capability():
    attempts = plan_generation_mod._attempt_plan(_NoJsonModel(), _messages())
    assert all(json_mode is False for _, json_mode in attempts)


# ---------------------------------------------------------------- 重试语义

def test_first_generous_budget_success_returns_immediately(monkeypatch):
    result, calls = _run(monkeypatch, [(GOOD, "想" * 4000, "stop", 4002)])
    assert result.finish_reason == "stop"
    assert result.text == GOOD
    assert len(calls) == 1
    assert calls[0]["max_tokens"] == plan_generation_mod._output_budgets(_Model(), _messages())[0]


def test_provider_400_falls_back_to_next_budget(monkeypatch):
    """供应商不认大预算时不能整单失败，退到登记值继续。"""
    error = ProviderError("max_tokens too large", status_code=400)
    result, calls = _run(monkeypatch, [error, (GOOD, "", "stop", 0)])
    assert result.text == GOOD
    assert [item["max_tokens"] for item in calls] == [
        plan_generation_mod._output_budgets(_Model(), _messages())[0],
        _Model.max_output_tokens,
    ]


def test_non_400_provider_error_is_not_swallowed(monkeypatch):
    adapter = _ScriptedAdapter([ProviderError("boom", status_code=500)])
    monkeypatch.setattr(plan_generation_mod, "pool", _Pool(adapter))
    with pytest.raises(ProviderError):
        asyncio.run(plan_generation_mod._generate_text("plan-x", adapter, _Model(), _messages()))


def test_truncated_output_is_returned_instead_of_retried(monkeypatch):
    """被截断就别换预算重问了：换小了只会更短，该做的是续写（见 _complete_text）。"""
    truncated = GOOD[:70]
    result, calls = _run(monkeypatch, [(truncated, "想", "length", 3000)])
    assert result.truncated is True
    assert result.text == truncated
    assert len(calls) == 1


# ---------------------------------------------------------------- 截断抢救

def test_salvage_keeps_only_complete_task_objects():
    hard = (
        '{"product":"p","summary":"s","tasks":['
        '{"uid":"T1","title":"a"},{"uid":"T2","title":"b"},{"uid":"T3","ti'
    )
    assert [item["uid"] for item in plan_generation_mod._salvage_tasks(hard)] == ["T1", "T2"]


def test_salvage_returns_nothing_when_first_object_is_incomplete():
    assert plan_generation_mod._salvage_tasks('{"product":"p","tasks":[{"uid":"T1","ti') == []


def test_salvage_ignores_output_without_tasks():
    assert plan_generation_mod._salvage_tasks("这里是一段没有 JSON 的解释文字") == []


def test_salvage_handles_braces_and_quotes_inside_strings():
    tricky = (
        '{"tasks":[{"uid":"T1","title":"a { 括号 } 与 \\" 引号"},'
        '{"uid":"T2","title":"b"}]}'
    )
    assert [item["uid"] for item in plan_generation_mod._salvage_tasks(tricky)] == ["T1", "T2"]


# ---------------------------------------------------------------- 诊断文案

def test_empty_content_blames_reasoning_budget():
    result = plan_generation_mod._CallResult(reasoning="想" * 9000, reasoning_tokens=8192,
                           finish_reason="length", budget=16384)
    message = plan_generation_mod._explain_empty(result, _Model())
    assert "思考" in message
    assert "8192" in message


def test_empty_content_reports_truncation_without_reasoning():
    result = plan_generation_mod._CallResult(text="", finish_reason="length", budget=4096)
    message = plan_generation_mod._explain_empty(result, _Model())
    assert "截断" in message
    assert "4096" in message


def test_extract_json_rejects_output_without_object():
    with pytest.raises(ValueError, match="没有 JSON"):
        plan_generation_mod._extract_json("只有解释文字")


def test_extract_json_rejects_object_without_tasks():
    with pytest.raises(ValueError, match="tasks"):
        plan_generation_mod._extract_json('{"product":"p"}')


def test_extract_json_strips_markdown_fence():
    assert plan_generation_mod._extract_json("```json\n" + GOOD + "\n```")["tasks"]


# ---------------------------------------------------------------- 适配器契约

def test_openai_adapter_captures_reasoning_and_finish_reason():
    """适配器必须把 reasoning_content 与 finish_reason 抬上来，否则上层无从诊断。"""
    from app.llm.providers.openai_chat import _parse_message

    message = _parse_message({
        "choices": [{
            "finish_reason": "length",
            "message": {"content": "", "reasoning_content": "先想一下"},
        }]
    })
    assert message.content == ""
    assert message.reasoning == "先想一下"


def test_usage_defaults_reasoning_tokens_to_zero():
    assert Usage().reasoning_tokens == 0
    assert Usage().total == 0
