"""门动作矩阵：12 决策 + 8 控制的完备性与状态值域（S13 · 02 C2）。"""

from __future__ import annotations

import pytest

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, Run, Workflow, new_run_id
from app.engine import gate_actions
from app.engine.gates import decide_gate, request_gate
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.main import app

IDEA = "给小团队做一个反馈收集工具"

DECISION_ACTIONS = [
    "approve", "edit_and_approve", "reject", "delegate", "waive", "accept_risk",
    "request_evidence", "retry_node", "rewind_checkpoint", "escalate", "abort", "noop_ack",
]


def _make_run() -> str:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text=IDEA)
        s.add(run)
        s.flush()
        run_id = run.id
    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))
    with session_scope() as s:
        for node in s.query(Node).filter(Node.run_id == run_id).all():
            node.status = "done"
    return run_id


def _node_id(run_id: str, key: str) -> int:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().id


def _node_status(run_id: str, key: str) -> str:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().status


def _prepare(action: str) -> tuple[str, dict, str]:
    run_id = _make_run()
    if action == "delegate":
        key = "discuss"
        gate = request_gate(run_id, _node_id(run_id, key))
        with session_scope() as s:
            s.get(Gate, gate["id"]).kind = "clarify"
        return run_id, gate, key
    if action == "retry_node":
        key = "verify"
        with session_scope() as s:
            node = s.get(Node, _node_id(run_id, key))
            node.status = "waiting_human"
            node.config_json = {"escalation": True, "escalation_reason": "验证命令失败"}
        return run_id, request_gate(run_id, _node_id(run_id, key)), key
    key = "gate_requirement"
    return run_id, request_gate(run_id, _node_id(run_id, key)), key


@pytest.fixture(autouse=True)
def _ledger_off(monkeypatch):
    """矩阵测试只关心状态迁移；账本的幂等/陈旧由 test_gate_decisions 覆盖。"""
    monkeypatch.setattr(settings, "gate_ledger", "off")


def test_action_matrix_is_total() -> None:
    assert tuple(gate_actions.DECISION_ACTIONS) == tuple(DECISION_ACTIONS)
    assert len(gate_actions.DECISION_ACTIONS) == 12
    assert len(gate_actions.CONTROL_ACTIONS) == 8
    for spec in (*gate_actions.DECISION_ACTIONS.values(),
                 *gate_actions.CONTROL_ACTIONS.values()):
        assert spec.action
        assert spec.scope in ("decision", "control")


def test_gate_status_domain_closed() -> None:
    assert set(gate_actions.GATE_STATUSES) == {"open", "approved", "rejected"}
    for spec in gate_actions.DECISION_ACTIONS.values():
        assert spec.gate_status is None or spec.gate_status in gate_actions.GATE_STATUSES
    for spec in gate_actions.CONTROL_ACTIONS.values():
        assert spec.gate_status is None


@pytest.mark.parametrize("action", DECISION_ACTIONS)
def test_every_decision_action_executes(action: str) -> None:
    run_id, gate, node_key = _prepare(action)
    kwargs: dict = {"gate_id": gate["id"], "action": action, "decided_by": "tester"}
    if action in ("reject", "rewind_checkpoint"):
        kwargs.update(feedback="需要修改", target_node="requirement")
    if action == "abort":
        kwargs["feedback"] = "停止这次运行"
    if action == "escalate":
        kwargs["escalated_to"] = "lead"

    result = decide_gate(**kwargs)
    spec = gate_actions.DECISION_ACTIONS[action]
    with session_scope() as s:
        gate_row = s.get(Gate, gate["id"])
        assert gate_row.status in gate_actions.GATE_STATUSES
        expected_gate = spec.gate_status or "open"
        assert gate_row.status == expected_gate
    if spec.node_status is not None:
        assert _node_status(run_id, node_key) == spec.node_status
    if action == "abort":
        with session_scope() as s:
            assert s.get(Run, run_id).status == "failed"
    if action == "escalate":
        assert result["escalated_to"] == "lead"
        assert _node_status(run_id, node_key) == "waiting_human"


def test_control_action_routes_are_wired() -> None:
    paths = set(app.openapi()["paths"])
    expected = {
        "/api/runs/{run_id}/pause",
        "/api/runs/{run_id}/resume",
        "/api/runs/{run_id}/stop",
        "/api/runs/{run_id}/nudge",
        "/api/gates/{gate_id}/reopen",
        "/api/nodes/{node_id}/retry",
        "/api/runs/{run_id}/gate-mode",
        "/api/runs/{run_id}/evidence",
    }
    assert expected <= paths
    assert set(gate_actions.CONTROL_ACTIONS) == {
        "pause", "resume", "stop", "nudge", "reopen_gate", "force_retry",
        "set_gate_mode", "export_evidence",
    }
