"""图声明的单测：形状、分层、指纹三件事，不建库不启服务。

最要紧的一条是 `test_keys_match_contract_shape`：它去 `packages/py/contracts` 里
读 `GraphSpec` 的真实字段名（ast 解析，不需要装包），和这里的键集合对齐。契约那边
改了字段而这里没跟，测试立刻红——这就是"同构但不耦合"的兜底方式。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.engine.graph_spec import (
    EDGE_KEYS,
    NODE_KEYS,
    PHASE_KEYS,
    SPEC_KEYS,
    GraphSpecError,
    content_hash,
    to_graph_spec,
)
from app.engine.plan_graph import PlannedGraph, TaskState, plan_graph

SECTIONS = ["1 需求分析", "1 需求分析", "2 架构设计", "2 架构设计", "3 接口实现", "3 接口实现"]


def contract_graph_spec_fields() -> list[str]:
    """从契约包源码里读 GraphSpec 的字段名——不装包也能对齐。"""
    root = Path(__file__).resolve()
    for parent in root.parents:
        candidate = parent / "packages" / "py" / "contracts" / "src" / "am_contracts" / "harness.py"
        if candidate.exists():
            return _dataclass_fields(candidate, "GraphSpec")
    pytest.skip("契约包不在仓库里")


def _dataclass_fields(path: Path, class_name: str) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return [item.target.id for item in node.body if isinstance(item, ast.AnnAssign)]
    raise AssertionError(f"{path} 里没有 {class_name}")


def three_section_plan():
    """三节课的图：按设计章节分组建，正好三条并行开发边，便于验证分层。"""
    tasks = [
        TaskState(index=index, design_section=section)
        for index, section in enumerate(SECTIONS)
    ]
    return plan_graph([], tasks, group_by="section")


def test_keys_match_contract_shape() -> None:
    assert list(SPEC_KEYS) == contract_graph_spec_fields()
    assert NODE_KEYS == ("uid", "name", "type_key", "role_key", "x", "y")
    assert EDGE_KEYS == ("from", "to", "kind", "label", "condition")
    assert PHASE_KEYS == ("index", "nodes")


def test_spec_carries_every_node_and_edge() -> None:
    planned = three_section_plan()
    spec = to_graph_spec(planned)

    assert set(spec) == set(SPEC_KEYS)
    # Start + 3 个开发 + 校验 + 复核 + 验收门 + End
    assert len(spec["nodes"]) == len(planned.nodes) == 8
    # 3N + 4：3 条并行 + 3 条交付 + 校验/裁决/通过 + 1 条返工 + 驳回
    assert len(spec["edges"]) == len(planned.managed) == 13
    uids = {node["uid"] for node in spec["nodes"]}
    for edge in spec["edges"]:
        assert set(edge) == set(EDGE_KEYS)
        assert edge["from"] in uids
        assert edge["to"] in uids


def test_node_positions_come_from_layout() -> None:
    spec = to_graph_spec(three_section_plan())
    start = next(node for node in spec["nodes"] if node["type_key"] == "entry.start")

    assert (start["x"], start["y"]) == (0.0, 0.0)
    assert all(node["x"] is not None for node in spec["nodes"])


def test_phases_start_single_and_end_last() -> None:
    spec = to_graph_spec(three_section_plan())
    phases = spec["phases"]

    # 六列：开始 / 开发 / 校验 / 复核 / 验收门 / 结束
    assert [phase["index"] for phase in phases] == [1, 2, 3, 4, 5, 6]
    start = next(node for node in spec["nodes"] if node["type_key"] == "entry.start")
    end = next(node for node in spec["nodes"] if node["type_key"] == "entry.end")
    stage = next(node for node in spec["nodes"] if node["type_key"] == "judge.sqa")
    guard = next(node for node in spec["nodes"] if node["type_key"] == "judge.senior")
    gate = next(node for node in spec["nodes"] if node["type_key"] == "human.gate")
    devs = {node["uid"] for node in spec["nodes"] if node["type_key"] == "exec.dev"}

    assert phases[0]["nodes"] == [start["uid"]]
    assert set(phases[1]["nodes"]) == devs
    assert phases[2]["nodes"] == [stage["uid"]]
    assert phases[3]["nodes"] == [guard["uid"]]
    assert phases[4]["nodes"] == [gate["uid"]]
    assert phases[-1]["nodes"] == [end["uid"]]


def test_back_edges_do_not_create_phases() -> None:
    """rework / reject 是回退边，必然成环；分层只能看前行边。"""
    planned = three_section_plan()
    assert any(kind in {"rework", "reject"} for *_rest, kind, _l, _c in planned.managed)
    spec = to_graph_spec(planned)  # 不抛异常即说明回退边被排除在分层之外
    assert len(spec["phases"]) == 6


def test_hash_is_stable_and_sensitive() -> None:
    first = to_graph_spec(three_section_plan())
    second = to_graph_spec(three_section_plan())

    assert first["definition_hash"] == second["definition_hash"]

    renamed = three_section_plan()
    renamed.nodes[0] = type(renamed.nodes[0])(
        uid=renamed.nodes[0].uid,
        type_key=renamed.nodes[0].type_key,
        name="改过的名字",
    )
    third = to_graph_spec(renamed)
    assert third["definition_hash"] != first["definition_hash"]


def test_content_hash_is_order_insensitive() -> None:
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})
    assert content_hash({"a": 1}) != content_hash({"a": 2})


def test_template_key_defaults_and_overrides() -> None:
    assert to_graph_spec(three_section_plan())["template_key"] == "plan"
    assert to_graph_spec(three_section_plan(), template_key="group_meeting")["template_key"] == (
        "group_meeting"
    )


def test_empty_graph_is_rejected() -> None:
    with pytest.raises(GraphSpecError, match="空图"):
        to_graph_spec(PlannedGraph())
