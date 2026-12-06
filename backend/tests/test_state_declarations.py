"""状态声明从「类型」到「图」再到「导出」的贯通（P0-3 S2，行为零变化）。

S2 只做登记与投影：字段一路能带过去、能读回来，但还没有任何强制（那是 S3）。
这组用例是给 S3/S4 留的地基——一旦哪层又把字段静默丢掉，这里先红。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.engine.graph_spec import to_graph_spec
from app.engine.node_types import registry
from app.engine.node_types.catalog import BUILTIN_TYPES, type_fingerprint
from app.graph.document import _node_row


def test_validate_normalises_and_dedupes_declarations() -> None:
    fields = registry.validate(
        {
            "name": "声明归一化",
            "kind": "exec",
            "executor_key": "prompt",
            "reads": ["artifact:review", " artifact:review ", "", None],
            "writes": ("result:issues",),
            "routes": ["pass", " block ", "pass"],
        },
        builtin=False,
    )
    assert fields["reads"] == ["artifact:review"]
    assert fields["writes"] == ["result:issues"]
    assert fields["routes"] == ["pass", "block"]


def test_validate_rejects_keys_outside_the_two_channels() -> None:
    with pytest.raises(registry.NodeTypeError) as caught:
        registry.validate(
            {"name": "错形状", "executor_key": "prompt", "writes": ["status"]},
            builtin=False,
        )
    assert caught.value.code == "state_key_invalid"


def test_validate_rejects_non_array_declarations() -> None:
    with pytest.raises(registry.NodeTypeError) as caught:
        registry.validate(
            {"name": "错类型", "executor_key": "prompt", "reads": "artifact:review"},
            builtin=False,
        )
    assert caught.value.code == "state_decl_invalid"


def test_builtin_catalog_declares_only_the_semantic_types() -> None:
    """S3 起：有真语义的类型带声明，其余 62 个仍是空声明（S5 再逐个收窄）。"""
    declared = {
        item["type_key"]
        for item in BUILTIN_TYPES
        if registry.validate(item, builtin=True)["writes"]
        or registry.validate(item, builtin=True)["reads"]
    }
    assert {"agent.task", "agent.review", "meeting.protocol", "verify.command", "gate.human"} <= declared
    for item in BUILTIN_TYPES:
        fields = registry.validate(item, builtin=True)
        if item["type_key"] not in declared:
            assert fields["reads"] == [] and fields["writes"] == [] and fields["routes"] == []


def test_fingerprint_tracks_declarations() -> None:
    """声明进指纹：改声明 = 改类型，升级时用户改过的行不会被覆盖。"""
    base = registry.validate({"name": "指纹", "executor_key": "prompt"}, builtin=False)
    with_decl = registry.validate(
        {"name": "指纹", "executor_key": "prompt", "writes": ["result:issues"]}, builtin=False
    )
    assert type_fingerprint(base) != type_fingerprint(with_decl)


def test_node_row_keeps_instance_level_declarations() -> None:
    """document 的规范化白名单不能把声明吃掉——这是 P0-4 踩过的坑。"""
    row = _node_row(
        {
            "uid": "n1",
            "name": "评审",
            "type_key": "agent.review",
            "reads": ["artifact:proposal"],
            "writes": ["result:verdict", "result:verdict"],
            "routes": ["pass"],
        }
    )
    assert row["reads"] == ["artifact:proposal"]
    assert row["writes"] == ["result:verdict"]
    assert row["routes"] == ["pass"]


def test_node_row_defaults_to_empty_lists() -> None:
    row = _node_row({"uid": "n2", "type_key": "agent.task"})
    assert row["reads"] == [] and row["writes"] == [] and row["routes"] == []


def test_graph_spec_exports_declarations() -> None:
    document: dict[str, Any] = {
        "nodes": [
            {
                "uid": "n1",
                "name": "评审",
                "type_key": "agent.review",
                "role_key": "reviewer",
                "reads": ["artifact:proposal"],
                "writes": ["result:verdict"],
                "routes": ["pass"],
            }
        ],
        "edges": [],
        "layout": {"n1": [0, 0]},
        "options": {},
    }
    spec = to_graph_spec(document, template_key="t")
    node = spec["nodes"][0]
    assert node["reads"] == ["artifact:proposal"]
    assert node["writes"] == ["result:verdict"]
    assert node["routes"] == ["pass"]
