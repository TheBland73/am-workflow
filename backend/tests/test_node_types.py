"""节点类型注册表：内置投影、用户自建、改动保护、调色板。

关注点不是 CRUD 本身，而是三条边界：
1. 内置类型是代码的定义，库里只是投影 —— 用户没改过就跟代码走，改过就完全不动。
2. 用户能扩展“类型”，但 executor_key 必须落在原语白名单里。
3. 内置类型不能删，只能停用（历史流程仍要能解析它）。
"""
from __future__ import annotations

import pytest

from app.db.base import init_db
from app.engine.node_types import (
    BUILTIN_TYPES,
    EXECUTORS,
    NodeTypeError,
    create_type,
    delete_type,
    get_type,
    list_types,
    palette,
    resolve_executor,
    seed_builtin_types,
    update_type,
)
from app.engine.node_types.catalog import PENDING_EXECUTORS, type_fields, type_fingerprint


@pytest.fixture(autouse=True)
def _seeded():
    init_db()
    seed_builtin_types()
    yield
    # 清掉用例里自建的 user 类型，避免污染共享临时库
    for item in list_types(include_disabled=True):
        if item["source"] == "user":
            delete_type(item["type_key"])


def _make(**over) -> dict:
    payload = {
        "type_key": "team.security_scan",
        "name": "安全扫描",
        "kind": "exec",
        "executor_key": "command",
        "description": "对构建产物跑一遍静态检查",
        "inputs": [{"key": "in", "label": "代码"}],
        "outputs": [{"key": "out", "label": "报告"}],
        "config": [{"key": "cmd", "label": "命令", "type": "text", "required": True}],
        "ui": {"group": "执行", "icon": "terminal"},
    }
    payload.update(over)
    return payload


def test_seed_is_idempotent_and_matches_catalog() -> None:
    first = seed_builtin_types()
    second = seed_builtin_types()
    assert first["created"] == 0  # fixture 已经种过一次
    # 第二次：没有任何改动，全部原样保留
    assert second["created"] == 0 and second["updated"] == 0
    assert second["kept"] == len(BUILTIN_TYPES)

    items = {item["type_key"]: item for item in list_types()}
    assert set(items) >= {item["type_key"] for item in BUILTIN_TYPES}
    assert items["gate.human"]["kind"] == "wait"
    assert items["gate.human"]["executor_key"] == "manual"
    assert items["agent.task"]["source"] == "builtin"
    assert items["agent.task"]["edited"] is False


def test_create_user_type() -> None:
    created = create_type(_make())
    assert created["type_key"] == "team.security_scan"
    assert created["source"] == "user"
    assert created["version"] == 1
    assert created["enabled"] is True
    assert get_type("team.security_scan")["config"][0]["key"] == "cmd"


def test_user_type_rejects_unknown_executor() -> None:
    with pytest.raises(NodeTypeError) as caught:
        create_type(_make(type_key="team.bad", executor_key="shell_eval"))
    assert caught.value.code == "executor_invalid"
    assert "prompt" in caught.value.hint


def test_user_type_rejects_bad_key_and_duplicate() -> None:
    with pytest.raises(NodeTypeError) as caught:
        create_type(_make(type_key="Team.Scan"))
    assert caught.value.code == "type_key_invalid"

    with pytest.raises(NodeTypeError) as reserved:
        create_type(_make(type_key="sys.internal"))
    assert reserved.value.code == "type_key_reserved"

    create_type(_make())
    with pytest.raises(NodeTypeError) as taken:
        create_type(_make())
    assert taken.value.code == "type_key_taken"


def test_duplicate_config_keys_rejected() -> None:
    with pytest.raises(NodeTypeError) as caught:
        create_type(_make(config=[{"key": "cmd"}, {"key": "cmd"}]))
    assert caught.value.code == "field_duplicate"


def test_update_bumps_version_and_marks_edited() -> None:
    update_type("agent.task", {"name": "自定义任务节点"})
    item = get_type("agent.task")
    assert item["name"] == "自定义任务节点"
    assert item["edited"] is True
    assert item["version"] == 2

    # 再 seed 一次：用户改过的行完全不动
    seed_builtin_types()
    assert get_type("agent.task")["name"] == "自定义任务节点"


def test_untouched_builtin_follows_catalog() -> None:
    """内置定义变化（这里用“指纹与字段不一致”模拟）时应被升级。"""
    from app.db.base import session_scope
    from app.db.models import NodeType

    seed_builtin_types()
    with session_scope() as s:
        row = s.query(NodeType).filter(NodeType.type_key == "verify.command").one()
        row.description = "上一版内置说明"
        row.builtin_hash = type_fingerprint(
            {
                "name": row.name,
                "kind": row.kind,
                "executor_key": row.executor_key,
                "description": "上一版内置说明",
                "inputs": row.inputs_json or [],
                "outputs": row.outputs_json or [],
                "config": row.config_schema_json or [],
                "ui": row.ui_json or {},
                "reads": row.reads_json or [],
                "writes": row.writes_json or [],
                "routes": row.routes_json or [],
            }
        )

    planted = seed_builtin_types()
    assert planted["updated"] == 1
    expected = next(item for item in BUILTIN_TYPES if item["type_key"] == "verify.command")
    assert get_type("verify.command")["description"] == expected["description"]


def test_builtin_cannot_be_deleted_but_can_be_disabled() -> None:
    with pytest.raises(NodeTypeError) as caught:
        delete_type("agent.task")
    assert caught.value.code == "builtin_locked"

    update_type("agent.task", {"enabled": False})
    keys = [item["type_key"] for item in list_types()]
    assert "agent.task" not in keys
    assert "agent.task" in [item["type_key"] for item in list_types(include_disabled=True)]

    update_type("agent.task", {"enabled": True})


def test_palette_groups_and_resolves() -> None:
    data = palette()
    assert {group["group"] for group in data["groups"]} >= {"执行", "人工"}
    assert len(data["executors"]) == len(EXECUTORS)
    assert {item["key"] for item in data["kinds"]} == {
        "exec", "wait", "fanout", "subflow", "control", "group"
    }
    assert resolve_executor("gate.human") == "manual"
    assert resolve_executor("fanout.tasks") == "fanout"


def test_palette_hides_pending_executors_but_keeps_them_resolvable() -> None:
    """调色板不给"选得到、跑不了"的类型；类型本身仍可解析（历史流程靠它）。"""
    data = palette()
    shown = {item["type_key"] for group in data["groups"] for item in group["items"]}
    hidden = {item["type_key"]: item for item in data["unavailable"]}

    assert shown and hidden
    assert not (shown & set(hidden)), "同一类型不能既在分组里又在 unavailable 里"
    assert all(item["executor_key"] in PENDING_EXECUTORS for item in hidden.values())
    assert all(item["reason"] for item in hidden.values())

    # loop 已实现（P-01）：它必须回到可选组，且不能再出现在隐藏组里。
    assert set(hidden) == {"wait.timer", "notify.webhook", "http.request", "subflow.run"}
    assert "loop.until" in shown
    assert resolve_executor("loop.until") == "loop"

    for type_key in hidden:
        # 隐藏只影响"新建时能不能选"，不影响解析已有节点。
        assert resolve_executor(type_key) in PENDING_EXECUTORS
        assert type_key in {item["type_key"] for item in list_types()}


def test_resolve_rejects_missing_and_disabled() -> None:
    with pytest.raises(NodeTypeError) as missing:
        resolve_executor("nope.nothing")
    assert missing.value.code == "not_found"

    update_type("loop.until", {"enabled": False})
    try:
        with pytest.raises(NodeTypeError) as disabled:
            resolve_executor("loop.until")
        assert disabled.value.code == "disabled"
    finally:
        update_type("loop.until", {"enabled": True})


def test_catalog_fields_are_canonical() -> None:
    """同一份声明无论字段顺序如何，指纹都必须一致（否则升级会误判）。"""
    a = type_fields({"name": "A", "kind": "exec", "executor_key": "prompt", "inputs": [], "outputs": []})
    b = type_fields({"outputs": [], "inputs": [], "executor_key": "prompt", "kind": "exec", "name": "A"})
    assert type_fingerprint(a) == type_fingerprint(b)
    assert len(type_fingerprint(a)) == 64


@pytest.mark.asyncio
async def test_loop_runs_a_bounded_round_instead_of_pending_error() -> None:
    """`loop` 原语能真的跑完一轮：不再抛"执行器尚未实现"，并且轮数有界。"""
    from app.engine.node_types.catalog.common import LOOP_DEFAULT_MAX_ROUNDS, LOOP_MAX_ROUNDS_CAP
    from app.engine.node_types.dispatch import dispatch, round_budget
    from app.engine.runners import NodeContext

    assert "loop" not in PENDING_EXECUTORS
    assert resolve_executor("loop.until") == "loop"

    def ctx(attempt_no: int, config: dict) -> NodeContext:
        return NodeContext(
            run_id="run-1",
            node_id=1,
            node_key="n1",
            type="AGENT",
            name="循环",
            phase="idea",
            config=config,
            assignee={},
            attempt_id=1,
            attempt_no=attempt_no,
            type_key="loop.until",
        )

    budget = {"condition": "outputs.done == true", "max_rounds": 2}
    first = await dispatch(ctx(1, budget))
    assert first == {"summary": "循环第 1/2 轮，走 done", "rounds": 1, "max_rounds": 2, "exhausted": False}

    # 越过预算就走 exhausted，不会无限重跑
    last = await dispatch(ctx(3, budget))
    assert last["rounds"] == 3 and last["exhausted"] is True

    # 配置写错或写大都收敛到可跑的预算
    assert round_budget(ctx(1, {"max_rounds": "oops"})) == LOOP_DEFAULT_MAX_ROUNDS
    assert round_budget(ctx(1, {"max_rounds": 0})) == 1
    assert round_budget(ctx(1, {"max_rounds": LOOP_MAX_ROUNDS_CAP * 10})) == LOOP_MAX_ROUNDS_CAP
