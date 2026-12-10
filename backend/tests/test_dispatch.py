"""执行侧分发：旧 type 兼容表、type_key 优先、治理失败必须暴露。

这一层的价值是「类型可扩展，但执行语义收敛到少量原语」。因此用例集中在三条：
1. 17 个模板节点用的旧 type 全部有兼容映射，且 summary 文案与改造前逐字一致；
2. 节点带 type_key 时以它为准，且原语决定实现路由（评审 / 任务执行 / 文档 Agent）；
3. 显式指定的类型不存在或被停用时直接失败，不静默退回旧分支。
"""
from __future__ import annotations

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine import runners
from app.engine.node_types import seed_builtin_types
from app.engine.node_types.catalog import BUILTIN_TYPES
from app.engine.node_types.dispatch import (
    LEGACY,
    PENDING,
    dispatch,
    resolve,
    type_key_for,
)
from app.engine.runners import NodeContext, NodeFailureError


@pytest.fixture(autouse=True)
def _seeded():
    init_db()
    seed_builtin_types()
    yield


def _ctx(**over) -> NodeContext:
    base = dict(
        run_id="run-1",
        node_id=1,
        node_key="n1",
        type="PASS",
        name="节点",
        phase="idea",
        config={},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )
    base.update(over)
    return NodeContext(**base)


# ---------------- 兼容表 ----------------

@pytest.mark.parametrize("legacy", sorted(LEGACY))
def test_every_legacy_type_maps_to_a_real_executor(legacy: str):
    key, executor = resolve("", legacy)
    assert key == LEGACY[legacy][0]
    assert executor == LEGACY[legacy][1]


def test_legacy_table_covers_all_template_node_types():
    """模板里出现过的 type 一个都不能漏，否则升级后旧流程跑不动。"""
    covered = set(LEGACY)
    assert {"PASS", "AGENT", "VERIFY", "REVIEW", "TASKGRAPH"} <= covered
    assert {"DECISION", "RESTORE", "CHECKPOINT"} <= covered


# ---------------- type_key 优先 ----------------

def test_type_key_wins_over_legacy_type():
    ctx = _ctx(type="AGENT", type_key="verify.command")
    assert type_key_for(ctx) == "verify.command"
    assert resolve(type_key_for(ctx), "AGENT") == ("verify.command", "command")


def test_type_key_falls_back_to_config():
    ctx = _ctx(type="AGENT", config={"type_key": "agent.review"})
    assert type_key_for(ctx) == "agent.review"


def test_unknown_explicit_type_fails_loudly():
    with pytest.raises(NodeFailureError) as exc:
        resolve("nope.nothing", "AGENT")
    assert exc.value.fatal
    assert "nope.nothing" in str(exc.value)


def test_disabled_type_fails_when_explicit_but_falls_back_when_implicit(monkeypatch):
    """治理层把类型停用后：显式引用必须炸，旧流程（没写 type_key）仍要能跑。

    用 monkeypatch 模拟「查询即报停用」，不去改共享临时库里的内置类型 ——
    改内置会 bump version，污染按版本号断言的用例。
    """
    import app.engine.node_types.dispatch as dispatch_mod
    from app.engine.node_types import NodeTypeError

    def fake_resolve(type_key: str) -> str:
        if type_key == "agent.task":
            raise NodeTypeError("disabled", "类型已停用", "在节点类型页面启用它")
        return "prompt"

    monkeypatch.setattr(dispatch_mod, "resolve_executor", fake_resolve)

    # 显式引用停用类型：治理层的问题必须暴露
    with pytest.raises(NodeFailureError):
        resolve("agent.task", "AGENT")

    # 旧流程没写 type_key：仍按兼容表跑完，不能因为治理层改动而全线中断
    assert resolve("", "AGENT") == ("agent.task", "prompt")


# ---------------- dispatch 行为 ----------------

@pytest.mark.asyncio
async def test_dispatch_keeps_legacy_summaries():
    assert await dispatch(_ctx(type="PASS")) == {"summary": "输入已记录"}
    assert await dispatch(_ctx(type="DECISION")) == {"summary": "无分支条件，直接放行"}
    assert await dispatch(_ctx(type="RESTORE")) == {"summary": "RESTORE 节点通过"}
    assert await dispatch(_ctx(type="CHECKPOINT")) == {"summary": "CHECKPOINT 节点通过"}


@pytest.mark.asyncio
async def test_dispatch_routes_review_to_review_runner(monkeypatch):
    calls: list[str] = []

    async def fake_review(ctx):
        calls.append("review")
        return {"summary": "评审完成"}

    monkeypatch.setattr(runners, "_run_review", fake_review)
    result = await dispatch(_ctx(type="REVIEW", name="评审"))

    assert calls == ["review"]
    assert result["summary"] == "评审完成"


@pytest.mark.asyncio
async def test_dispatch_routes_task_agent_to_dev(monkeypatch):
    async def fake_dev(ctx):
        return {"summary": "dev"}

    async def fake_doc(ctx):
        return {"summary": "doc"}

    monkeypatch.setattr(runners, "_run_dev", fake_dev)
    monkeypatch.setattr(runners, "_run_doc_agent", fake_doc)

    assert (await dispatch(_ctx(type="AGENT", config={"task_uid": "T1"})))["summary"] == "dev"
    assert (await dispatch(_ctx(type="AGENT", config={})))["summary"] == "doc"


@pytest.mark.asyncio
async def test_dispatch_rejects_unknown_type():
    with pytest.raises(NodeFailureError) as exc:
        await dispatch(_ctx(type="WHAT"))
    assert exc.value.fatal


@pytest.mark.asyncio
async def test_dispatch_reports_unimplemented_executor(monkeypatch):
    """PENDING 表非空时仍要给出可读错误（防御后续新原语"选得到、跑不了"）。"""
    import app.engine.node_types.dispatch as dispatch_mod

    assert PENDING == {}
    monkeypatch.setattr(dispatch_mod, "handlers", lambda: {})
    monkeypatch.setattr(dispatch_mod, "PENDING", {"timer": "定时等待"})
    with pytest.raises(NodeFailureError) as exc:
        await dispatch(_ctx(type="AGENT", type_key="wait.timer"))
    assert exc.value.fatal
    assert "定时等待" in str(exc.value)


# ---------------- timer / http / subflow / loop 原语 ----------------

@pytest.mark.asyncio
async def test_timer_primitive_waits_and_handles_until():
    result = await dispatch(_ctx(type="AGENT", type_key="wait.timer", config={"delay_s": 0}))
    assert result["waited_s"] == 0
    assert result["capped"] is False

    past = await dispatch(
        _ctx(type="AGENT", type_key="wait.timer", config={"until": "2000-01-01T00:00:00+00:00"})
    )
    assert past["waited_s"] == 0

    with pytest.raises(NodeFailureError) as exc:
        await dispatch(_ctx(type="AGENT", type_key="wait.timer", config={"until": "not-a-time"}))
    assert exc.value.fatal


@pytest.mark.asyncio
async def test_http_primitive_sends_request(monkeypatch):
    import app.engine.node_types.dispatch as dispatch_mod

    calls: list[dict] = []

    async def fake_send(method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        return 200, '{"ok": true}'

    monkeypatch.setattr(dispatch_mod, "_send_http", fake_send)
    result = await dispatch(_ctx(
        type="AGENT",
        type_key="http.request",
        config={"url": "https://example.invalid/api", "method": "post", "body": {"a": 1}},
    ))
    assert result["status"] == 200
    assert result["body"] == '{"ok": true}'
    assert calls[0]["method"] == "POST"
    assert calls[0]["json_body"] == {"a": 1}

    async def failing_send(method, url, **kwargs):
        return 500, "boom"

    monkeypatch.setattr(dispatch_mod, "_send_http", failing_send)
    with pytest.raises(NodeFailureError) as exc:
        await dispatch(_ctx(
            type="AGENT", type_key="http.request", config={"url": "https://example.invalid/api"}
        ))
    assert exc.value.fatal is False
    assert "500" in str(exc.value)


@pytest.mark.asyncio
async def test_subflow_primitive_validates_template():
    result = await dispatch(_ctx(
        type="AGENT", type_key="subflow.run", config={"template_key": "sdlc_v1"}
    ))
    assert result["handoff"] is True
    assert result["template_key"] == "sdlc_v1"
    assert result["node_count"] > 0

    with pytest.raises(NodeFailureError) as exc:
        await dispatch(_ctx(
            type="AGENT", type_key="subflow.run", config={"template_key": "nope_v9"}
        ))
    assert exc.value.fatal
    assert "nope_v9" in str(exc.value)

    with pytest.raises(NodeFailureError) as missing:
        await dispatch(_ctx(type="AGENT", type_key="subflow.run", config={}))
    assert missing.value.fatal


@pytest.mark.asyncio
async def test_loop_primitive_bounded_rounds():
    first = await dispatch(_ctx(
        type="AGENT", type_key="loop.until", config={"max_rounds": 2}, attempt_no=1
    ))
    assert first["exhausted"] is False
    assert first["rounds"] == 1

    capped = await dispatch(_ctx(
        type="AGENT", type_key="loop.until", config={"max_rounds": 2}, attempt_no=3
    ))
    assert capped["exhausted"] is True
    assert capped["max_rounds"] == 2

    fallback = await dispatch(_ctx(
        type="AGENT", type_key="loop.until", config={"max_rounds": "many"}, attempt_no=1
    ))
    assert fallback["max_rounds"] == 3


# ---------------- 模板对类型的引用 ----------------

def test_template_nodes_declare_registered_types():
    """模板 17 个节点都写明 type_key，且每个都指向已注册的类型。

    这是「模板即类型引用」的最小保证：模板里写错一个类型键，
    真实运行时会在节点上炸，而不是在保存时。
    """
    from app.engine.templates import workflow_definition

    definition = workflow_definition("sdlc_v1")
    nodes = definition["nodes"]
    known = {item["type_key"] for item in BUILTIN_TYPES}
    assert len(nodes) == 17
    for node in nodes:
        assert node.get("type_key"), f"{node['key']} 缺 type_key"
        assert node["type_key"] in known, f"{node['key']} 指向未注册类型 {node['type_key']}"


def test_instantiate_nodes_carries_type_key():
    """模板的 type_key 要落进节点 config，执行侧才读得到。"""
    from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition

    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="类型引用测试"))
        s.flush()

    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))

    with session_scope() as s:
        rows = s.query(Node).filter(Node.run_id == run_id).all()
        by_key = {row.node_key: (row.config_json or {}).get("type_key") for row in rows}

    assert by_key["idea"] == "core.pass"
    assert by_key["discuss"] == "meeting.protocol"
    assert by_key["review"] == "meeting.protocol"
    assert by_key["confirm"] == "meeting.protocol"
    assert by_key["taskgraph"] == "core.taskgraph"
    assert by_key["expand_exec"] == "core.taskgraph"
    assert by_key["verify"] == "verify.command"
    assert by_key["gate_accept"] == "gate.human"
    assert all(value for value in by_key.values()), by_key
