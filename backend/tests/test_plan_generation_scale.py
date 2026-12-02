"""PM 任务分解的规模化：任意设计规格都能生成，不靠某一份规格的特例。

这批用例针对「换一份设计规格就报错」的三条真实通路：
输出比一次调用更长（续写）、输入比上下文更大（分块）、JSON 前后夹着别的花括号（健壮提取）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine import plan_generation as plan_generation_mod
from app.engine import planner as planner_mod
from app.llm.types import Message, ProviderError, StreamEvent, Usage

PART1 = (
    '{"product":"p","summary":"s","tasks":[{"uid":"T1","title":"a"},'
    '{"uid":"T2","ti'
)
PART2 = 'tle":"b"}]}'
WHOLE = PART1 + PART2

GOOD = '{"product":"p","summary":"s","tasks":[{"uid":"T1","title":"a"}]}'


class _Model:
    model_name = "fake"
    display_name = "假模型"
    max_output_tokens = 8192
    context_window = 65536
    cap_json = True
    provider = 1


class _Tight(_Model):
    """小上下文模型：输入上限必须跟着收缩，否则连输入都放不下。"""

    context_window = 8192


class _ScriptedAdapter:
    def __init__(self, script):
        self.script = list(script)
        self.calls: list[dict] = []

    async def stream(self, messages, tools, params):
        self.calls.append({
            "max_tokens": params.max_tokens,
            "json_mode": params.json_mode,
            "messages": list(messages),
        })
        if not self.script:
            raise AssertionError("脚本用尽：调用次数超出预期")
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
            usage=Usage(input_tokens=1000, output_tokens=500, reasoning_tokens=reasoning_tokens),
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


async def _noop_publish(*args, **kwargs):
    return None


@pytest.fixture(autouse=True)
def _fake_env(monkeypatch):
    monkeypatch.setattr(plan_generation_mod, "_plan_alive", lambda plan_id: True)
    monkeypatch.setattr(plan_generation_mod.plan_bus, "publish", _noop_publish)


def _messages(chars: int = 100) -> list[Message]:
    return [Message(role="system", content="s" * 100),
            Message(role="user", content="u" * chars)]


def _doc(sections: int, body: int) -> str:
    return "# 设计规格\n\n" + "\n\n".join(
        f"## {index} 章节 {index}\n\n" + ("正文内容。" * (body // 5)) for index in range(1, sections + 1)
    )


def _env(monkeypatch, script):
    adapter = _ScriptedAdapter(script)
    monkeypatch.setattr(plan_generation_mod, "pool", _Pool(adapter))
    return adapter


# ---------------------------------------------------------------- 健壮提取

def test_extract_json_ignores_braces_in_surrounding_prose():
    """模型爱在正文里写「{共 30 条}」这类花括号，首尾取位置会直接切错。"""
    payload = '以下是任务清单 {共 2 条}：\n' + WHOLE + '\n（完）'
    assert [item["uid"] for item in plan_generation_mod._extract_json(payload)["tasks"]] == ["T1", "T2"]


def test_extract_json_skips_earlier_object_without_tasks():
    """先给一段示例对象再给正式结果时，要取带 tasks 的那一个。"""
    payload = '{"example": true}\n' + WHOLE
    assert plan_generation_mod._extract_json(payload)["tasks"]


def test_extract_json_reports_missing_tasks_when_object_exists():
    with pytest.raises(ValueError, match="tasks"):
        plan_generation_mod._extract_json('说明 {"a": 1} 结束')


def test_salvage_dedupes_repeated_uid_after_continuation():
    doubled = WHOLE + WHOLE
    assert [item["uid"] for item in plan_generation_mod._salvage_tasks(doubled)] == ["T1", "T2"]


# ---------------------------------------------------------------- 续写

def test_continuation_splices_truncated_output(monkeypatch):
    """被截断时接着写，而不是把半份结果直接交给下游。"""
    adapter = _env(monkeypatch, [(PART1, "", "length", 0), (PART2, "", "stop", 0)])
    result = asyncio.run(plan_generation_mod._complete_text("plan-x", adapter, _Model(), _messages()))
    assert result.text == WHOLE
    assert result.finish_reason == "stop"
    assert len(adapter.calls) == 2
    # 续写必须关掉 JSON 模式：assistant 预填与 response_format 多数供应商不能共存
    assert adapter.calls[1]["json_mode"] is False
    assert adapter.calls[1]["messages"][-2].role == "assistant"
    assert adapter.calls[1]["messages"][-1].role == "user"


def test_continuation_prefers_restarted_output(monkeypatch):
    """模型有时不理「接着写」，直接重头写一遍：要认出来并采信新的一份。"""
    adapter = _env(monkeypatch, [(PART1, "", "length", 0), (WHOLE, "", "stop", 0)])
    result = asyncio.run(plan_generation_mod._complete_text("plan-x", adapter, _Model(), _messages()))
    assert result.text == WHOLE


def test_continuation_stops_when_no_progress(monkeypatch):
    """续写没进展就不再要了：同一段输入反复请求只会烧钱。"""
    adapter = _env(monkeypatch, [(PART1, "", "length", 0), ("啊", "", "length", 0)] * 4)
    result = asyncio.run(plan_generation_mod._complete_text("plan-x", adapter, _Model(), _messages()))
    assert result.text == PART1
    assert len(adapter.calls) == 2


def test_continuation_is_bounded(monkeypatch):
    """每一段都确实补完了任务、但仍写不完时，续写次数必须有上限。"""
    script = [
        ('{"tasks":[{"uid":"T1","title":"a"},{"uid":"T2","ti', "", "length", 0),
        ('tle":"b"},{"uid":"T3","ti', "", "length", 0),
        ('tle":"c"},{"uid":"T4","ti', "", "length", 0),
        ('tle":"d"}]}', "", "stop", 0),
    ]
    adapter = _env(monkeypatch, script)
    result = asyncio.run(plan_generation_mod._complete_text("plan-x", adapter, _Model(), _messages()))
    assert len(adapter.calls) == 1 + plan_generation_mod._CONTINUATION_ROUNDS
    assert result.truncated is True
    assert [item["uid"] for item in plan_generation_mod._salvage_tasks(result.text)] == ["T1", "T2", "T3"]


def test_continuation_provider_error_keeps_partial(monkeypatch):
    adapter = _env(monkeypatch, [
        (PART1, "", "length", 0),
        ProviderError("boom", status_code=500),
    ])
    result = asyncio.run(plan_generation_mod._complete_text("plan-x", adapter, _Model(), _messages()))
    assert result.text == PART1
    assert any("续写第 1 段失败" in note for note in result.notes)


# ---------------------------------------------------------------- 输入预算与分块

def test_feed_limit_scales_with_context_window():
    big = plan_generation_mod._feed_char_limit(_Model())
    tight = plan_generation_mod._feed_char_limit(_Tight())
    assert tight < big == plan_generation_mod._MAX_FEED_CHARS
    assert tight >= plan_generation_mod._MIN_FEED_CHARS


def test_design_chunks_respect_limit_and_cover_every_section():
    doc = _doc(24, 400)
    limit = 3000
    chunks = plan_generation_mod._design_chunks(doc, limit)
    assert len(chunks) > 1
    assert all(len(chunk) <= limit for chunk in chunks)
    joined = "\n".join(chunks)
    for index in range(1, 25):
        assert f"章节 {index}" in joined


def test_design_chunks_hard_split_oversized_section():
    doc = "## 唯一章节\n\n" + ("很长的正文。" * 400)
    chunks = plan_generation_mod._design_chunks(doc, 1000)
    assert len(chunks) > 1
    assert all(len(chunk) <= 1000 for chunk in chunks)
    assert sum(len(chunk) for chunk in chunks) >= len(doc) - 50


def test_design_chunks_without_headings_falls_back_to_paragraphs():
    doc = "\n\n".join("段落" * 100 for _ in range(10))
    chunks = plan_generation_mod._design_chunks(doc, 1200)
    assert len(chunks) > 1
    assert all(len(chunk) <= 1200 for chunk in chunks)


# ---------------------------------------------------------------- 分批合并

def test_merge_batches_renumbers_and_drops_cross_batch_deps():
    batch1 = [
        {"uid": "T1", "title": "甲"},
        {"uid": "T2", "title": "乙", "deps": ["T1", "T9"]},
    ]
    batch2 = [{"uid": "T1", "title": "丙", "deps": ["T1"]}]
    tasks, dropped = plan_generation_mod._merge_batches([batch1, batch2])
    assert [task["uid"] for task in tasks] == ["T1", "T2", "T3"]
    assert tasks[1]["deps"] == ["T1"]
    assert tasks[2]["deps"] == []      # 跨批引用（本批 T1 是它自己）不能留成悬空
    assert dropped == 2


def test_merge_batches_dedupes_same_title():
    tasks, _ = plan_generation_mod._merge_batches([
        [{"uid": "T1", "title": "重复 标题"}],
        [{"uid": "T1", "title": "重复标题"}],
    ])
    assert len(tasks) == 1


# ---------------------------------------------------------------- 端到端编排

def test_generate_tasks_single_call_for_short_spec(monkeypatch):
    adapter = _env(monkeypatch, [(GOOD, "", "stop", 0)])
    data, warnings, raw = asyncio.run(
        plan_generation_mod._generate_tasks("plan-x", adapter, _Model(), "产品", _doc(2, 200))
    )
    assert len(adapter.calls) == 1
    assert data["tasks"][0]["uid"] == "T1"
    assert warnings == []
    assert raw and raw[0] == GOOD


def test_generate_tasks_splits_long_spec_for_small_context(monkeypatch):
    """同一份超长规格，在大窗口模型上一次完成；小窗口模型必须分批，而不是 400。"""
    doc = _doc(20, 400)
    assert len(doc) > plan_generation_mod._feed_char_limit(_Tight())
    script = [
        ('{"tasks":[{"uid":"T1","title":"批一甲"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"批二甲"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"批三甲"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"批四甲"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"批五甲"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"批六甲"}]}', "", "stop", 0),
    ]
    adapter = _env(monkeypatch, script)
    data, warnings, raw = asyncio.run(
        plan_generation_mod._generate_tasks("plan-x", adapter, _Tight(), "产品", doc)
    )
    assert len(adapter.calls) > 1
    assert [task["uid"] for task in data["tasks"]] == [
        f"T{index}" for index in range(1, len(data["tasks"]) + 1)
    ]
    assert warnings == []
    assert len(raw) == len(adapter.calls)


def test_generate_tasks_survives_one_failed_batch(monkeypatch):
    """一批失败不该让整份计划作废：剩下的照样出计划，并明确告知缺了哪批。"""
    doc = _doc(20, 400)
    script = [
        ('{"tasks":[{"uid":"T1","title":"甲"}]}', "", "stop", 0),
        ProviderError("boom", status_code=500),
        ('{"tasks":[{"uid":"T1","title":"乙"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"丙"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"丁"}]}', "", "stop", 0),
        ('{"tasks":[{"uid":"T1","title":"戊"}]}', "", "stop", 0),
    ]
    adapter = _env(monkeypatch, script)
    data, warnings, _raw = asyncio.run(
        plan_generation_mod._generate_tasks("plan-x", adapter, _Tight(), "产品", doc)
    )
    assert data["tasks"]
    codes = {item["code"] for item in warnings}
    assert "partial_batches" in codes


def test_generate_tasks_fails_loudly_when_every_batch_fails(monkeypatch):
    doc = _doc(20, 400)
    adapter = _env(monkeypatch, [ProviderError("boom", status_code=500)] * 12)
    with pytest.raises(ValueError, match="仍没有可解析的任务"):
        asyncio.run(plan_generation_mod._generate_tasks("plan-x", adapter, _Tight(), "产品", doc))


def test_generate_tasks_repairs_once_when_output_is_not_json(monkeypatch):
    adapter = _env(monkeypatch, [("我想了想，但不给 JSON", "", "stop", 0),
                                 (GOOD, "", "stop", 0)])
    data, _warnings, _raw = asyncio.run(
        plan_generation_mod._generate_tasks("plan-x", adapter, _Model(), "产品", _doc(2, 200))
    )
    assert data["tasks"][0]["uid"] == "T1"
    assert len(adapter.calls) == 2


def test_generate_tasks_raises_with_salvaged_warning(monkeypatch):
    """单批被截断且续写无进展时，抢救结果必须带告警显式标出。"""
    adapter = _env(monkeypatch, [(PART1, "", "length", 0)] * 6)
    data, warnings, _raw = asyncio.run(
        plan_generation_mod._generate_tasks("plan-x", adapter, _Model(), "产品", _doc(2, 200))
    )
    assert [task["uid"] for task in data["tasks"]] == ["T1"]
    assert warnings and warnings[0]["code"] == "truncated_output"


# ---------------------------------------------------------------- 数量区间随规格规模变化

def test_task_bounds_scale_with_sections():
    """固定 8–40 只适合一次生成的短规格；长规格拆分后必然超过 40，上限要跟着放宽。"""
    assert planner_mod.task_bounds(0) == (8, 40)
    assert planner_mod.task_bounds(10) == (8, 40)
    assert planner_mod.task_bounds(20) == (8, 40)
    assert planner_mod.task_bounds(40) == (8, 80)
    assert planner_mod.task_bounds(200) == (8, 160)


def _plan_tasks(count: int, section: str = "1 章节 1") -> list[dict]:
    return [
        {
            "uid": f"T{index}",
            "title": f"实现第{index}个模块",
            "description": "读取上游契约，落地实现并补单元测试，产出可复用的接口与日志。",
            "deps": [f"T{index - 1}"] if index > 1 else [],
            "design_section": section,
            "acceptance": ["接口返回 200", "失败重试三次"],
            "role": "dev",
            "effort": "M",
            "priority": "P1",
        }
        for index in range(1, count + 1)
    ]


def test_validate_plan_accepts_many_tasks_for_large_spec():
    """大规格被拆成 60 条任务是正常的，不该判成错误。"""
    design = _doc(40, 60)
    result = planner_mod.validate_plan(_plan_tasks(60), design)
    assert result["ok"] is True, result["errors"]


def test_validate_plan_still_rejects_many_tasks_for_small_spec():
    """小规格产出 60 条任务仍然是拆分粒度过细，必须报出来。"""
    design = _doc(3, 60)
    result = planner_mod.validate_plan(_plan_tasks(60), design)
    assert result["ok"] is False
    error = next(item for item in result["errors"] if item["code"] == "task_count")
    assert error["details"]["upper"] == 40


def test_validate_plan_rejects_too_few_tasks_for_large_spec():
    design = _doc(40, 60)
    result = planner_mod.validate_plan(_plan_tasks(3), design)
    assert result["ok"] is False
    assert any(item["code"] == "task_count" for item in result["errors"])


def test_single_call_prompt_carries_computed_range(monkeypatch):
    """单次调用也要把区间写进提示，而不是让模型记住 8–40。"""
    design = _doc(40, 60)
    lower, upper = planner_mod.task_bounds(len(planner_mod.extract_sections(design)))
    assert upper > 40
    adapter = _env(monkeypatch, [(GOOD, "", "stop", 0)])
    asyncio.run(plan_generation_mod._generate_tasks("plan-x", adapter, _Model(), "产品", design))
    prompt = adapter.calls[0]["messages"][1].content
    assert f"{lower}–{upper}" in prompt
    assert "8–40" not in prompt


def test_chunk_prompt_scales_per_batch():
    """分批时每批按自己覆盖的章节给区间，避免单批吃光全局额度。"""
    chunk = _doc(5, 60)
    width = len(planner_mod.extract_sections(chunk))
    prompt = plan_generation_mod._chunk_prompt("产品", chunk, 1, 4, _doc(40, 60))
    assert f"3–{width * plan_generation_mod.TASKS_PER_SECTION_BATCH}" in prompt, prompt


def test_chunk_prompt_caps_wide_batch():
    prompt = plan_generation_mod._chunk_prompt("产品", _doc(60, 60), 1, 1, _doc(60, 60))
    assert f"3–{plan_generation_mod.MAX_TASKS_PER_BATCH}" in prompt


# ---------------------------------------------------------------- 跨供应商的截断识别

@pytest.mark.parametrize("reason", ["length", "max_tokens", "MAX_TOKENS",
                                    "max-output-tokens", "token_limit"])
def test_length_stop_variants_are_recognized(reason):
    """三家协议说法不同，只认 length 会让非 OpenAI 供应商的截断完全不可见。"""
    assert plan_generation_mod._is_length_stop(reason) is True


@pytest.mark.parametrize("reason", ["stop", "end_turn", "STOP", "",
                                    "SAFETY", "tool_calls"])
def test_non_length_stops_are_not_truncation(reason):
    assert plan_generation_mod._is_length_stop(reason) is False


def test_done_event_carries_stop_reason_from_message(monkeypatch):
    """非流式适配器把停止原因挂在 message 上，采集侧必须读它，否则续写永不触发。"""

    class _Adapter:
        async def stream(self, messages, tools, params):
            yield StreamEvent(kind="text_delta", text=PART1)
            yield StreamEvent(
                kind="done",
                message=Message(role="assistant", content=PART1, stop_reason="max_tokens"),
            )

    class _P:
        async def slot(self, provider):
            return asyncio.Semaphore(1)

    monkeypatch.setattr(plan_generation_mod, "pool", _P())
    result = asyncio.run(plan_generation_mod._generate_text("plan-x", _Adapter(), _Model(), _messages()))
    assert result.truncated is True
    assert result.finish_reason == "max_tokens"
