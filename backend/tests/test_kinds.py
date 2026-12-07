"""kind 投影：类型键是唯一作者字段，旧 kind 只是投影（P1-4）。

这四条是双写退出的守卫：
1. 投影表与 dispatch 的兼容表一致（旧行仍能被认出来）；
2. 模板里一个节点都不许再写旧 kind；
3. 落库时 kind 只能由类型键投影，写侧无法造出「type 与 config 互相矛盾」的行；
4. 反查是幂等的（key → kind → key 不漂移）。
"""
from __future__ import annotations

from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow
from app.engine.node_types import dispatch, kinds
from app.engine.node_types.registry import seed_builtin_types
from app.engine.templates import (
    WORKFLOW_FILES,
    instantiate_nodes,
    load_definition,
    seed_defaults,
    workflow_definition,
)


def _prepare() -> None:
    init_db()
    seed_builtin_types()
    seed_defaults()


def test_projection_matches_dispatch_compat_table() -> None:
    """投影表和 dispatch 的旧 kind 兼容表必须指向同一组类型键。"""
    for legacy_kind, (key, _executor, _label) in dispatch.LEGACY.items():
        assert key in kinds.KIND_BY_KEY, f"{legacy_kind} 的类型键 {key} 没进投影表"
        if legacy_kind == "RESTORE":
            continue  # RESTORE 与 CHECKPOINT 共用 core.checkpoint，见 kinds 模块注释
        assert kinds.kind_for(key) == legacy_kind
    # 每个类型键都能反查到 kind，且反查结果稳定
    for key, kind in kinds.KIND_BY_KEY.items():
        assert kinds.key_for(kind)
        assert kinds.kind_for(kinds.key_for(kind)) == kind


def test_templates_write_type_key_only() -> None:
    """模板节点只写类型键；投影必须是已注册的 kind（不认识就会落成空串）。"""
    for key in WORKFLOW_FILES:
        definition = load_definition(key)
        for node in definition["nodes"]:
            assert "type" not in node, f"{key}:{node['key']} 还在写旧 kind"
            assert node.get("type_key"), f"{key}:{node['key']} 缺类型键"
            assert kinds.kind_for(node["type_key"]), f"{key}:{node['key']} 的类型键没有投影"


def test_instantiated_nodes_cannot_contradict_their_type_key() -> None:
    """落库后 kind 一定是类型键的投影：写侧没有第二个决定 kind 的地方。"""
    _prepare()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id="kinds-run", workflow_id=workflow_id, status="created"))
        s.flush()
    definition = workflow_definition("sdlc_v1")
    created = instantiate_nodes("kinds-run", definition)
    assert created == len(definition["nodes"])
    with session_scope() as s:
        rows = s.query(Node).filter(Node.run_id == "kinds-run").all()
        assert len(rows) == created
        for row in rows:
            config = dict(row.config_json or {})
            assert config.get("type_key"), f"{row.node_key} 丢了类型键"
            assert row.type == kinds.kind_for(config["type_key"]), row.node_key


def test_unknown_type_key_projects_to_fallback_only() -> None:
    """用户自建类型没有旧 kind：投影给空串，不猜一个看起来合理的值。"""
    assert kinds.kind_for("user.custom") == ""
    assert kinds.kind_for("user.custom", fallback="AGENT") == "AGENT"
    assert kinds.key_for("NOT_A_KIND") == ""
