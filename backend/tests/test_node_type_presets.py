"""六原语 + 预设：类型收敛后的世界观。

三个边界（D8 / 红线 8）：

1. **原语只有六个**，就是 ``KINDS`` 的那六个 ``kind``；不新增 kind 值。
2. **内置类型是预设**，不是新能力：它 = 一个原语 + 一组参数（executor、默认 config、端口）。
   老数据、老模板、老 plan 行里写的 ``agent.task`` 这类键照旧能解析、照旧能跑。
3. **解析顺序**是 预设 → 原语名 → 自建类型，未知才报 not_found；
   预设的声明在代码里，库行只是投影，所以库没种也能解析。
"""
from __future__ import annotations

import pytest

from app.db.base import init_db, session_scope
from app.engine.node_types import (
    BUILTIN_TYPES,
    EXECUTORS,
    KINDS,
    NodeTypeError,
    PRESETS,
    PRIMITIVES,
    PRIMITIVE_DEFAULTS,
    create_type,
    delete_type,
    get_type,
    list_types,
    palette,
    resolve,
    resolve_executor,
    seed_builtin_types,
)
from app.engine.node_types.presets import capability_for, handler_for, legacy_kind_for


@pytest.fixture(autouse=True)
def _seeded():
    init_db()
    seed_builtin_types()
    yield
    for item in list_types(include_disabled=True):
        if item["source"] == "user":
            delete_type(item["type_key"])
    # 用例可能删过内置行，补种回来，别把脏库留给下一个用例
    seed_builtin_types()


def test_primitives_are_exactly_the_six_kinds() -> None:
    """六原语 = 已有 kind 枚举，不新增值。"""
    assert PRIMITIVES == tuple(KINDS)
    assert len(PRIMITIVES) == 6
    assert {item["primitive"] for item in list_types()} <= set(PRIMITIVES)


def test_every_builtin_type_is_a_preset_of_a_primitive() -> None:
    """72 个内置声明一个不丢：每个都映射到某个原语。"""
    assert set(PRESETS) == {str(item["type_key"]) for item in BUILTIN_TYPES}
    assert set(PRESETS) == {item["type_key"] for item in list_types()}

    for key, (primitive, declaration) in PRESETS.items():
        assert primitive in PRIMITIVES
        assert primitive == declaration["kind"], f"{key} 的原语必须就是它的 kind"
        assert declaration["executor_key"] in EXECUTORS


def test_resolve_prefers_preset_then_primitive() -> None:
    preset = resolve("agent.task")
    assert preset["type_key"] == "agent.task"
    assert preset["primitive"] == "exec"
    assert preset["preset"] is True
    assert preset["executor_key"] == "prompt"
    assert preset["source"] == "builtin"

    primitive = resolve("exec")
    assert primitive["type_key"] == "exec"
    assert primitive["primitive"] == "exec"
    assert primitive["preset"] is False
    assert primitive["executor_key"] == "prompt"
    assert primitive["source"] == "primitive"

    # 六个原语名都能直接当类型用，执行器取 PRIMITIVE_DEFAULTS
    for key in PRIMITIVES:
        item = resolve(key)
        assert item["executor_key"] == PRIMITIVE_DEFAULTS[key]["executor_key"]


def test_preset_resolves_even_without_db_row() -> None:
    """声明在代码里、库是投影：删掉投影行，老流程仍要能跑。"""
    from app.db.models import NodeType

    with session_scope() as session:
        session.query(NodeType).filter(NodeType.type_key == "agent.review").delete()
    assert get_type("agent.review") is None  # 投影没了

    item = resolve("agent.review")  # 预设仍解析得出
    assert item["executor_key"] == "prompt" and item["primitive"] == "exec"
    assert item["name"] and item["config"] is not None
    seed_builtin_types()


def test_disabled_preset_still_errors() -> None:
    from app.engine.node_types import update_type

    update_type("loop.until", {"enabled": False})
    try:
        with pytest.raises(NodeTypeError) as disabled:
            resolve("loop.until")
        assert disabled.value.code == "disabled"
    finally:
        update_type("loop.until", {"enabled": True})


def test_unknown_type_still_not_found() -> None:
    with pytest.raises(NodeTypeError) as missing:
        resolve("nope.nothing")
    assert missing.value.code == "not_found"
    with pytest.raises(NodeTypeError):
        resolve_executor("")


def test_primitive_name_cannot_be_a_user_type() -> None:
    """原语名是公共词汇：自建类型不许占，差异写节点参数。"""
    with pytest.raises(NodeTypeError) as reserved:
        create_type(
            {
                "type_key": "exec",
                "name": "冒名",
                "kind": "exec",
                "executor_key": "prompt",
                "description": "",
                "inputs": [],
                "outputs": [],
            }
        )
    assert reserved.value.code == "type_key_reserved"


def test_palette_offers_six_primitives_with_counts() -> None:
    """调色板"一屏"的抓手：顶层恒 6 条原语，item 带 primitive 供前端折叠。"""
    data = palette()
    assert [item["key"] for item in data["primitives"]] == list(PRIMITIVES)
    assert all(item["label"] for item in data["primitives"])
    available = [item for group in data["groups"] for item in group["items"]]
    assert {item["primitive"] for item in available} <= set(PRIMITIVES)
    assert all("preset" in item and "primitive" in item for item in available)
    # count 只统计"可新建"的类型（pending 执行器的进 unavailable）
    assert sum(item["count"] for item in data["primitives"]) == len(available)
    assert len(data["unavailable"]) + len(available) == len(list_types())


@pytest.mark.asyncio
async def test_dispatch_uses_preset_handler_for_type_key(monkeypatch):
    """老 plan 行写的是 type_key：走预设参数，`agent.review` 落到 review 实现。"""
    from app.engine import nodes as runners
    from app.engine.node_types.dispatch import dispatch
    from app.engine.nodes import NodeContext

    calls: list[str] = []

    async def fake_review(ctx):
        calls.append("review")
        return {"summary": "评审完成"}

    async def fake_doc(ctx):
        calls.append("doc")
        return {"summary": "doc"}

    monkeypatch.setattr(runners, "_run_review", fake_review)
    monkeypatch.setattr(runners, "_run_doc_agent", fake_doc)

    ctx = NodeContext(
        run_id="run-1",
        node_id=1,
        node_key="n1",
        type="REVIEW",
        name="评审",
        phase="idea",
        config={"type_key": "agent.review"},
        assignee={},
        attempt_id=1,
        attempt_no=1,
        type_key="agent.review",
    )
    assert (await dispatch(ctx))["summary"] == "评审完成"
    assert calls == ["review"]


def test_preset_parameters_are_handlers_not_branches() -> None:
    assert handler_for("agent.task") == "doc_or_dev"
    assert handler_for("agent.review") == "review"
    assert handler_for("core.pass") == ""  # 该原语只有一个实现，不需要参数
    assert capability_for("verify.command") == "verify"
    assert capability_for("core.pass") == ""
    # 旧 kind 也登记在预设里（kinds.KIND_BY_KEY 从这派生，一处真相）
    assert legacy_kind_for("gate.human") == "HUMAN_GATE"
    assert legacy_kind_for("fanout.tasks") == ""
