"""图声明的单测：形状、分层、指纹三件事，不建库不启服务。

P0-4 S4 起这里**不再有「键集合对齐契约包」的断言**（ADR-0007 判据 6）：同构的判据
换成运行期——`run_spec` 把这份 dict 交给内核前按契约数据类过一遍，契约加字段而这里
没跟，装配时就报错。单测只负责导出逻辑本身：document 进、声明出，一一对应。

夹具是一份手写的 document（五个节点、六条边，含一条 rework 回退边），它模拟的是
`plan_graphs.document` 的真实形状，不是 `plan_graph` 的输出——所以测的是导出，不是布局。
"""
from __future__ import annotations

import pytest

from app.engine.graph_spec import (
    DEFAULT_TEMPLATE_KEY,
    GraphSpecError,
    content_hash,
    structure_hash,
    to_graph_spec,
    validate_spec,
)


def sample_document() -> dict:
    """五节点六边的图：开始 →(parallel) 两个实现 →(flow) 评审 →(flow) 结束，外加一条返工边。"""
    return {
        "version": 1,
        "template_key": "plan",
        "options": {"group_by": "type"},
        "nodes": [
            {"uid": "N1", "name": "开始", "type_key": "entry.start", "role_key": "", "order_index": 0},
            {"uid": "N2", "name": "实现 A", "type_key": "exec.dev", "role_key": "dev", "order_index": 1},
            {"uid": "N3", "name": "实现 B", "type_key": "exec.dev", "role_key": "dev", "order_index": 2},
            {"uid": "N4", "name": "评审", "type_key": "judge.sqa", "role_key": "verify", "order_index": 3},
            {"uid": "N5", "name": "结束", "type_key": "entry.end", "role_key": "", "order_index": 4},
        ],
        "edges": [
            {"from": "N1", "to": "N2", "kind": "parallel", "label": "", "condition": "", "managed": True},
            {"from": "N1", "to": "N3", "kind": "parallel", "label": "", "condition": "", "managed": True},
            {"from": "N2", "to": "N4", "kind": "flow", "label": "", "condition": "", "managed": True},
            {"from": "N3", "to": "N4", "kind": "flow", "label": "", "condition": "", "managed": True},
            {"from": "N4", "to": "N5", "kind": "flow", "label": "", "condition": "", "managed": True},
            {"from": "N4", "to": "N2", "kind": "rework", "label": "返工", "condition": "", "managed": True},
        ],
        "layout": {
            "N1": [0.0, 0.0],
            "N2": [120.0, 40.0],
            "N3": [120.0, 120.0],
            "N4": [240.0, 80.0],
            "N5": [360.0, 80.0],
        },
    }


def test_spec_carries_every_node_and_edge() -> None:
    document = sample_document()
    spec = to_graph_spec(document)

    assert len(spec["nodes"]) == len(document["nodes"]) == 5
    assert len(spec["edges"]) == len(document["edges"]) == 6
    uids = {node["uid"] for node in spec["nodes"]}
    for edge in spec["edges"]:
        assert edge["from"] in uids
        assert edge["to"] in uids
    assert spec["template_key"] == "plan"


def test_positions_come_from_layout() -> None:
    spec = to_graph_spec(sample_document())
    by_uid = {node["uid"]: node for node in spec["nodes"]}

    assert (by_uid["N1"]["x"], by_uid["N1"]["y"]) == (0.0, 0.0)
    assert (by_uid["N4"]["x"], by_uid["N4"]["y"]) == (240.0, 80.0)


def test_nodes_without_layout_have_no_position() -> None:
    document = sample_document()
    document["layout"] = {"N1": [0.0, 0.0]}
    spec = to_graph_spec(document)
    by_uid = {node["uid"]: node for node in spec["nodes"]}

    assert (by_uid["N5"]["x"], by_uid["N5"]["y"]) == (None, None)


def test_phases_follow_forward_edges_only() -> None:
    """rework 是回退边，不进分层；四个前行层：开始 / 两个实现 / 评审 / 结束。"""
    phases = to_graph_spec(sample_document())["phases"]

    assert [phase["index"] for phase in phases] == [1, 2, 3, 4]
    assert phases[0]["nodes"] == ["N1"]
    assert phases[1]["nodes"] == ["N2", "N3"]
    assert phases[2]["nodes"] == ["N4"]
    assert phases[3]["nodes"] == ["N5"]


def test_forward_cycle_is_rejected() -> None:
    document = sample_document()
    document["edges"].append(
        {"from": "N5", "to": "N1", "kind": "flow", "label": "", "condition": "", "managed": True}
    )
    with pytest.raises(GraphSpecError, match="前行边成环"):
        to_graph_spec(document)


def test_hash_is_stable_and_sensitive() -> None:
    first = to_graph_spec(sample_document())
    second = to_graph_spec(sample_document())

    assert first["definition_hash"] == second["definition_hash"]

    renamed = sample_document()
    renamed["nodes"][1]["name"] = "改过的名字"
    assert to_graph_spec(renamed)["definition_hash"] != first["definition_hash"]


def test_structure_hash_ignores_coordinates() -> None:
    """拖节点不该让「结构换版」：否则用户一动卡片，机器排的列号就被作废。"""
    document = sample_document()
    before = structure_hash(document)
    before_spec = to_graph_spec(document)["definition_hash"]

    document["layout"]["N2"] = [999.0, 999.0]
    assert structure_hash(document) == before
    assert to_graph_spec(document)["definition_hash"] != before_spec

    document["nodes"][1]["name"] = "换了名字"
    assert structure_hash(document) != before


def test_template_key_defaults_and_overrides() -> None:
    document = sample_document()
    assert to_graph_spec(document)["template_key"] == document["template_key"]
    assert to_graph_spec(document, template_key="group_meeting")["template_key"] == (
        "group_meeting"
    )

    plain = sample_document()
    plain.pop("template_key")
    assert to_graph_spec(plain)["template_key"] == DEFAULT_TEMPLATE_KEY


def test_empty_graph_is_rejected() -> None:
    with pytest.raises(GraphSpecError, match="空图"):
        to_graph_spec({"nodes": [], "edges": [], "layout": {}})


def test_content_hash_is_order_insensitive() -> None:
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})
    assert content_hash({"a": 1}) != content_hash({"a": 2})


def test_contract_drift_fails_at_runtime_not_in_a_test() -> None:
    """S4 换掉的兜底：契约加字段而导出没跟上，构造器当场炸，不靠键集合断言维持两份一致。"""
    spec = to_graph_spec(sample_document())
    spec["unexpected_field"] = 1
    with pytest.raises(GraphSpecError, match="不同构"):
        validate_spec(spec)

    missing = to_graph_spec(sample_document())
    missing.pop("template_key")  # 契约里唯一没有默认值的字段
    with pytest.raises(GraphSpecError, match="不同构"):
        validate_spec(missing)
