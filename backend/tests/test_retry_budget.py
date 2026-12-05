"""人工放行后的重试预算：点「通过」要真的买到一整套重试机会。

背景是 dev_T3：三次尝试都用尽步数转人工，人点「通过」后 ``_attempts_used`` 仍是 3，
``max_attempts`` 也是 3，于是第 4 次一失败立刻又开一扇门——人只会觉得「点同意没用」。
现在放行那一刻记下 ``retry_baseline``，预算从基线之后重新算。
"""

from __future__ import annotations

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, Run, Workflow, new_run_id
from app.engine.gates import decide_gate, get_gate, request_gate
from app.engine.orchestrator.failures import _attempts_used
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition


def _make_run() -> str:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text="演示想法")
        s.add(run)
        s.flush()
        run_id = run.id
    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))
    return run_id


def _node_id(run_id: str, key: str) -> int:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().id


def _finish(run_id: str) -> None:
    with session_scope() as s:
        s.get(Run, run_id).status = "finished"


def _exhaust(node_id: int, times: int, error: str = "超过最大步数 16，Agent 未声明完成") -> None:
    """写收据：真实执行过的失败尝试（不是重启留下的空转收据）。"""
    with session_scope() as s:
        for i in range(times):
            s.add(NodeAttempt(node_id=node_id, attempt_no=i + 1, status="failed", error=error))


def test_approve_escalation_records_the_retry_baseline() -> None:
    run_id = _make_run()
    node_id = _node_id(run_id, "requirement")
    _exhaust(node_id, 3)
    with session_scope() as s:
        node = s.get(Node, node_id)
        node.status = "waiting_human"
        node.max_attempts = 3
        node.config_json = {"feedback": "超过最大步数 16，Agent 未声明完成", "escalation": True}
    gate = request_gate(run_id, node_id, feedback="超过最大步数 16，Agent 未声明完成",
                        kind="escalation")
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")

    with session_scope() as s:
        config = dict(s.get(Node, node_id).config_json or {})
    assert config["retry_baseline"] == 3
    assert "escalation" not in config
    assert _attempts_used(node_id) == 3
    assert _attempts_used(node_id, 3) == 0
    _finish(run_id)


def test_budget_after_the_baseline_is_a_full_round() -> None:
    """基线之后再失败，用的仍然是完整的 max_attempts，而不是"一次就满"。"""
    run_id = _make_run()
    node_id = _node_id(run_id, "requirement")
    _exhaust(node_id, 3)
    with session_scope() as s:
        node = s.get(Node, node_id)
        node.status = "waiting_human"
        node.max_attempts = 3
        node.config_json = {"feedback": "超过最大步数 16", "escalation": True}
    gate = request_gate(run_id, node_id, feedback="超过最大步数 16", kind="escalation")
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")

    # 放行后第 1、2 次失败仍应重试（预算从 0 重新算）
    _exhaust(node_id, 2)
    assert _attempts_used(node_id, 3) == 2
    _finish(run_id)


def test_restart_receipts_do_not_eat_the_budget() -> None:
    """热重启留下的空转收据不算尝试：它们不是模型真的跑过一轮。"""
    run_id = _make_run()
    node_id = _node_id(run_id, "requirement")
    _exhaust(node_id, 2)
    _exhaust(node_id, 3, error="进程重启，尝试已被回收")
    assert _attempts_used(node_id) == 2
    _finish(run_id)


def test_deciding_without_escalation_leaves_no_baseline() -> None:
    """普通门（不是失败转人工）通过时不需要重置预算，别给节点塞无用键。"""
    run_id = _make_run()
    node_id = _node_id(run_id, "gate_proposal")
    gate = request_gate(run_id, node_id)
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")
    with session_scope() as s:
        node = s.get(Node, node_id)
        assert node.status == "done"
        assert "retry_baseline" not in dict(node.config_json or {})
    assert get_gate(gate["id"])["status"] == "approved"
    _finish(run_id)
