"""P1-2 发布模板：装载、节点数、type_key 可解析、图无环与验收顺序。"""

from __future__ import annotations

import pytest

from app.db.base import init_db
from app.engine.graph import compute_waves
from app.engine.node_types import dispatch, kinds
from app.engine.node_types.registry import seed_builtin_types
from app.engine.templates import WORKFLOW_FILES, load_definition

NEW_NODES = {"package": "verify", "acceptance_map": "package", "build_android": "package"}


@pytest.fixture(autouse=True)
def _types() -> None:
    """节点类型在库里查（dispatch.resolve 走 DB），先种一遍内置类型。"""
    init_db()
    seed_builtin_types()


def _nodes(definition: dict) -> dict[str, dict]:
    return {node["key"]: node for node in definition["nodes"]}


def test_release_template_registered_and_loadable() -> None:
    """模板键要登记在 WORKFLOW_FILES 里，否则 load_definition 直接拒收。"""
    assert WORKFLOW_FILES["sdlc_v1_release"] == "sdlc_workflow_release.json"
    definition = load_definition("sdlc_v1_release")
    assert definition["key"] == "sdlc_v1_release"
    assert definition["name"]


def test_release_template_adds_exactly_three_nodes() -> None:
    """原图 17 个节点，发布图只多三个：package / acceptance_map / build_android。"""
    original = load_definition("sdlc_v1")
    release = load_definition("sdlc_v1_release")
    assert len(original["nodes"]) == 17
    assert len(release["nodes"]) == 20
    extra = set(_nodes(release)) - set(_nodes(original))
    assert extra == set(NEW_NODES)
    # 老节点集不许被动过：节点键与依赖除了约定的三处调整都保持原样
    before = _nodes(original)
    after = _nodes(release)
    changed = {key for key in before if before[key].get("deps") != after[key].get("deps")}
    assert changed == {"delivery", "gate_accept"}


def test_new_nodes_reuse_registered_type_key() -> None:
    """三个新节点都复用现成的 verify.command，本批不新增节点类型。

    意图变了（P1-4）：定义不再手写旧 kind —— kind 由类型键投影，双写已退出。
    所以这里断言「定义里没有 kind、投影得到 VERIFY」，而不是断言两个字段相等。
    """
    nodes = _nodes(load_definition("sdlc_v1_release"))
    for key in NEW_NODES:
        node = nodes[key]
        assert "type" not in node
        assert node["type_key"] == "verify.command"
        projected = kinds.kind_for(node["type_key"])
        assert projected == "VERIFY"
        assert dispatch.resolve(node["type_key"], projected) == ("verify.command", "command")
    assert nodes["package"]["config"] == {
        "mode": "release_package", "release": {"name": "", "version": "0.1.0"},
    }
    assert nodes["acceptance_map"]["config"] == {"mode": "acceptance_map"}
    assert nodes["build_android"]["config"] == {
        "mode": "build_android", "platform": "android",
    }


def test_release_graph_is_acyclic_and_ordered() -> None:
    """图能算出波次（说明无环），且 gate_accept 排在 delivery 与发布支线之后。"""
    nodes = _nodes(load_definition("sdlc_v1_release"))
    waves = compute_waves({key: list(node.get("deps") or []) for key, node in nodes.items()})
    assert set(waves) == set(nodes)
    assert waves["package"] > waves["verify"]
    assert waves["acceptance_map"] > waves["package"]
    assert waves["build_android"] > waves["package"]
    assert waves["delivery"] > waves["package"]
    assert waves["gate_accept"] > waves["delivery"]
    assert waves["gate_accept"] > waves["acceptance_map"]
    assert waves["gate_accept"] > waves["build_android"]


def test_original_template_still_has_17_nodes() -> None:
    """发布图是新增文件，旧模板一个节点都不许动。"""
    assert len(load_definition("sdlc_v1")["nodes"]) == 17
