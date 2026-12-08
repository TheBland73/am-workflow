"""表态归一：模型少写 index / 写成字典 / 写成单个对象时不该整轮重来。"""

from __future__ import annotations

from app.meeting.protocols.discussion.validators import _normalize_stances, _validate_stances


def _validate(required: list[str]):
    return _validate_stances(required)


def test_dict_keyed_by_index_becomes_list() -> None:
    data = {"stances": {"D1": {"level": 1, "reason": ""}, "D2": {"level": 5, "reason": "会拖慢"}}}
    issues = _validate(["D1", "D2"])(data)
    assert issues == []
    assert [row["index"] for row in data["stances"]] == ["D1", "D2"]


def test_missing_index_is_aligned_by_order() -> None:
    data = {"stances": [{"level": 1, "reason": ""}, {"level": 5, "reason": "反对：范围太大"}]}
    issues = _validate(["D7", "D9"])(data)
    assert issues == []
    assert [row["index"] for row in data["stances"]] == ["D7", "D9"]


def test_alias_field_carries_index() -> None:
    data = {"stances": [{"point_id": "D3", "level": "支持"}]}
    issues = _validate(["D3"])(data)
    assert issues == []
    assert data["stances"][0]["index"] == "D3"
    assert data["stances"][0]["level"] == 1


def test_single_object_is_wrapped() -> None:
    data = {"stances": {"level": 1, "reason": "没问题"}}
    issues = _validate(["D1"])(data)
    assert issues == []
    assert data["stances"] == [{"level": 1, "reason": "没问题", "index": "D1"}]


def test_json_string_is_parsed() -> None:
    data = {"stances": '[{"index": "D1", "level": 1}]'}
    issues = _validate(["D1"])(data)
    assert issues == []


def test_still_reports_missing_points_after_alignment() -> None:
    data = {"stances": [{"index": "D1", "level": 1}]}
    issues = _validate(["D1", "D2"])(data)
    assert any("D2" in item for item in issues)


def test_alignment_skips_already_covered_points() -> None:
    data = {"stances": [{"index": "D2", "level": 1}, {"level": 1}]}
    _normalize_stances(data, ["D1", "D2"])
    assert [row["index"] for row in data["stances"]] == ["D2", "D1"]


def test_level_from_free_text() -> None:
    data = {"stances": [{"index": "D1", "stance": "反对：会拖慢", "reason": "会拖慢上线"}]}
    assert _validate(["D1"])(data) == []
    assert data["stances"][0]["level"] == 5


def test_level_alias_word() -> None:
    data = {"stances": [{"index": "D1", "attitude": "有保留", "reason": "担心性能"}]}
    assert _validate(["D1"])(data) == []
    assert data["stances"][0]["level"] == 2


def test_nested_items_wrapper() -> None:
    data = {"stances": {"items": [{"index": "D1", "level": 1}]}}
    assert _validate(["D1"])(data) == []


def test_outer_key_aliases_are_moved_into_stances() -> None:
    """真机输出会写 decisions / statements / points / responses：都按 stances 处理。"""
    for key in ("decisions", "statements", "points", "responses"):
        data = {key: [{"index": "D1", "level": 1}]}
        assert _validate(["D1"])(data) == []
        assert [row["index"] for row in data["stances"]] == ["D1"]


def test_restance_instruction_carries_the_json_schema() -> None:
    """每次 speak 都是独立调用：restance 必须自带 schema，不能写「格式同上」。"""
    from app.meeting.protocols.discussion.constants import RESTANCE_INSTRUCTION
    assert '"stances"' in RESTANCE_INSTRUCTION
    assert '"index"' in RESTANCE_INSTRUCTION and '"level"' in RESTANCE_INSTRUCTION
    assert "格式同上" not in RESTANCE_INSTRUCTION
