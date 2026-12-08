"""JSON 提取：模型先写解释、用围栏、带尾逗号时也能拿到真正的对象。"""

from __future__ import annotations

from app.engine.agent_loop import _extract_json


def test_plain_object() -> None:
    assert _extract_json('{"stances": [{"index": "D1", "level": 1}]}') == {
        "stances": [{"index": "D1", "level": 1}]}


def test_prose_before_and_after_the_object() -> None:
    text = '好的，我的表态如下：{"stances": [{"index": "D1", "level": 1}]} 请查收。'
    assert _extract_json(text) == {"stances": [{"index": "D1", "level": 1}]}


def test_fenced_block_with_trailing_prose() -> None:
    text = '```json\n{"ok": false, "issues": [{"problem": "没写依据"}]}\n```\n以上。'
    assert _extract_json(text) == {"ok": False, "issues": [{"problem": "没写依据"}]}


def test_trailing_comma_is_tolerated() -> None:
    assert _extract_json('{"stances": [{"index": "D1", "level": 1},],}') == {
        "stances": [{"index": "D1", "level": 1}]}


def test_picks_the_largest_object_not_an_inline_example() -> None:
    """正文里先给了一个小示例，真正的答案在后面：取最大/最完整的那个。"""
    text = ('字段示例 {"index": "D1"}，下面是正式输出：'
            '{"stances": [{"index": "D1", "level": 1, "reason": "理由足够长"}, '
            '{"index": "D2", "level": 5, "reason": "反对的理由"}]}')
    value = _extract_json(text)
    assert value is not None and len(value["stances"]) == 2


def test_returns_none_when_no_object() -> None:
    assert _extract_json("我没有按格式回答") is None
