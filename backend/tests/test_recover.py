"""进程重启后的恢复流程 Orchestrator.recover()。

测试夹具把编排器实例上的 recover 换成了空操作（各用例共用一个库，启动应用时不把别的
用例留下的运行拉起来）；这里直接调用类上的原方法。重新拉起换成记录调用，不真的调度。
恢复流程会扫到库里别的用例留下的未结束运行，所以断言只针对本用例自己建的运行。
"""
from __future__ import annotations

import asyncio

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, Run, Workflow, new_run_id
from app.engine.events import load_events
from app.engine.gates import get_gate, open_gate_for_run, request_gate
from app.engine.orchestrator import Orchestrator, orchestrator
from app.engine.templates import seed_defaults


def _run(status: str, **nodes) -> tuple[str, dict[str, int]]:
    """一个运行和它的几个节点。节点参数写状态，或 {"status": …, "config": …, "max_attempts": …}。"""
    init_db()
    seed_defaults()
    run_id = new_run_id()
    ids: dict[str, int] = {}
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id=run_id, workflow_id=workflow_id, status=status, config_json={}))
        s.flush()
        for order, (key, spec) in enumerate(nodes.items()):
            normalized = {"status": spec} if isinstance(spec, str) else spec
            node = Node(node_key=key, type="AGENT", name=key, run_id=run_id,
                        status=normalized["status"], order_index=order,
                        max_attempts=normalized.get("max_attempts", 3),
                        config_json=normalized.get("config") or {})
            s.add(node)
            s.flush()
            ids[key] = node.id
    return run_id, ids


def _attempt(node_id: int, status: str = "running", *, attempt_no: int = 1,
             error: str | None = None) -> int:
    with session_scope() as s:
        row = NodeAttempt(node_id=node_id, attempt_no=attempt_no, status=status, error=error)
        s.add(row)
        s.flush()
        return row.id


def _node_statuses(run_id: str) -> dict[str, str]:
    with session_scope() as s:
        rows = s.query(Node).filter(Node.run_id == run_id).all()
        return {row.node_key: row.status for row in rows}


def _gates(run_id: str) -> list[tuple[int, int, str]]:
    with session_scope() as s:
        rows = s.query(Gate).filter(Gate.run_id == run_id).order_by(Gate.id.asc()).all()
        return [(row.id, row.node_id, row.status) for row in rows]


def _recovered(run_id: str) -> list[dict]:
    return [event["payload"] for event in load_events(run_id) if event["type"] == "run_recovered"]


@pytest.fixture
def started(monkeypatch) -> list[str]:
    """记录恢复流程重新拉起了哪些运行；不真的调度。"""
    calls: list[str] = []
    monkeypatch.setattr(orchestrator, "start", calls.append)
    return calls


def _recover() -> None:
    asyncio.run(Orchestrator.recover(orchestrator))


def test_an_interrupted_node_is_reset_and_the_run_is_restarted(started) -> None:
    """进程重启时正在执行的节点：未回执的执行记录作废，节点回到待调度，发恢复事件并重新拉起。"""
    run_id, nodes = _run("running", collect="running", plan="pending")
    orphan = _attempt(nodes["collect"])
    receipted = _attempt(nodes["plan"], status="done")

    _recover()

    with session_scope() as s:
        orphan_row, done_row = s.get(NodeAttempt, orphan), s.get(NodeAttempt, receipted)
        assert (orphan_row.status, orphan_row.error, orphan_row.finished_at is not None) == (
            "failed", "进程重启，未回执的 attempt 作废", True)
        assert done_row.status == "done"            # 已回执的执行记录不动
    assert _node_statuses(run_id) == {"collect": "pending", "plan": "pending"}
    assert _recovered(run_id) == [{"reset_nodes": 1, "status": "running"}]
    assert run_id in started


def test_a_run_waiting_on_an_open_gate_keeps_that_gate(started) -> None:
    """等待人工且有开着的门：门原样保留，不重复开门，也不重新拉起。"""
    run_id, nodes = _run("running", gate="pending")
    gate = request_gate(run_id, nodes["gate"])

    _recover()

    assert _gates(run_id) == [(gate["id"], nodes["gate"], "open")]
    assert open_gate_for_run(run_id) == {"id": gate["id"], "node_id": nodes["gate"]}
    assert _recovered(run_id) == []
    assert run_id not in started


def test_a_waiting_node_without_an_open_gate_gets_a_new_one_with_the_feedback(
        started) -> None:
    """等待人工的节点却没有开着的门（上一扇已经有了决定）：补开一扇，带上节点上的反馈，
    免得运行一直等下去。已经有决定的旧门不算开着的门。"""
    run_id, nodes = _run("waiting_human", gate={
        "status": "waiting_human", "config": {"feedback": "请补充验收标准"}})
    with session_scope() as s:
        decided = Gate(run_id=run_id, node_id=nodes["gate"], status="approved")
        s.add(decided)
        s.flush()
        decided_id = decided.id

    _recover()

    opened = open_gate_for_run(run_id)
    assert opened is not None and opened["node_id"] == nodes["gate"]
    body = get_gate(opened["id"])
    assert body["feedback"] == "请补充验收标准"
    # 补开的门是失败升级门：带类型与载荷，前端才知道这是一张「需要你决定」的卡。
    assert body["kind"] == "escalation"
    assert body["payload"]["feedback"] == "请补充验收标准"
    assert body["payload"]["targets"] == ["gate"]
    assert _gates(run_id) == [(decided_id, nodes["gate"], "approved"),
                              (opened["id"], nodes["gate"], "open")]
    assert run_id not in started


def test_a_decided_gate_with_no_waiting_node_restarts_the_run(started) -> None:
    """门在崩溃前已被裁决、节点也回到了待调度：恢复要重新拉起运行，而不是永远挂着。"""
    run_id, nodes = _run("waiting_human", collect="pending")
    with session_scope() as s:
        s.add(Gate(run_id=run_id, node_id=nodes["collect"], status="approved"))

    _recover()

    assert run_id in started
    with session_scope() as s:
        opens = s.query(Gate).filter(Gate.run_id == run_id, Gate.status == "open").count()
    assert opens == 0                       # 已裁决的门不重开，只是把运行接着跑
    assert _node_statuses(run_id) == {"collect": "pending"}


def test_restart_noops_do_not_eat_the_retry_budget() -> None:
    """3 次预算里 2 次是热重启空转：真实只跑过 1 次，仍要带反馈重试而不是转人工。"""
    run_id, nodes = _run("running", discuss={"status": "running", "max_attempts": 3})
    node_id = nodes["discuss"]
    for attempt_no in (1, 2):
        _attempt(node_id, "failed", attempt_no=attempt_no,
                 error="进程重启，未回执的 attempt 作废")
    current = _attempt(node_id, "running", attempt_no=3)
    _, loaded = orchestrator._load(run_id)
    node = next(item for item in loaded if item["id"] == node_id)

    asyncio.run(orchestrator._handle_failure(run_id, node, current, 3, "模型调用失败", False))

    with session_scope() as s:
        row = s.get(Node, node_id)
        assert row.status == "pending"
        assert row.config_json["feedback"] == "模型调用失败"
        assert row.config_json["feedback_kind"] == "auto_retry"
    assert open_gate_for_run(run_id) is None       # 没转人工
    with session_scope() as s:
        attempts = s.query(NodeAttempt).filter(NodeAttempt.node_id == node_id).all()
    assert len(attempts) == 3                      # 三次收据都在，只是两次不算预算


def test_an_interrupted_node_in_a_waiting_run_is_reset_without_restarting(
        monkeypatch, started) -> None:
    """并行分支：一支在门上等人，另一支崩溃时还在执行。后者回到待调度；等人期间不重新拉起。"""
    run_id, nodes = _run("running", gate="pending", collect="running")
    gate = request_gate(run_id, nodes["gate"])
    _attempt(nodes["collect"])

    _recover()

    assert _node_statuses(run_id) == {"gate": "waiting_human", "collect": "pending"}
    assert _gates(run_id) == [(gate["id"], nodes["gate"], "open")]
    assert _recovered(run_id) == [{"reset_nodes": 1, "status": "waiting_human"}]
    assert run_id not in started


def test_a_cancelled_run_is_restarted_with_a_recovered_event(started) -> None:
    """运行被取消时节点已经回到待调度：没有可重置的节点，也发恢复事件（下游靠它确认恢复发生过）。"""
    run_id, _nodes = _run("running", collect="pending")

    _recover()

    assert _recovered(run_id) == [{"reset_nodes": 0, "status": "running"}]
    assert run_id in started


def test_a_created_run_is_started_without_a_recovered_event(started) -> None:
    run_id, _nodes = _run("created", collect="pending")

    _recover()

    assert run_id in started
    assert _recovered(run_id) == []


@pytest.mark.parametrize("status", ["finished", "failed", "stopped"])
def test_a_finished_run_is_left_alone(started, status) -> None:
    """结束的运行不重新拉起、不发事件；里面残留的执行中节点也原样保留。"""
    run_id, nodes = _run(status, collect="running")
    _attempt(nodes["collect"])

    _recover()

    assert run_id not in started
    assert load_events(run_id) == []
    assert _node_statuses(run_id) == {"collect": "running"}
