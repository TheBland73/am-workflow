"""门禁语义：驳回重置目标与其下游、通过推进、失败转人工确认后重试。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, Run, Workflow, new_run_id
from app.engine.gates import GateConflict, decide_gate, get_gate, request_gate
from app.engine.orchestrator import orchestrator
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.main import app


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


def _status(run_id: str, key: str) -> str:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().status


def _finish(run_id: str) -> None:
    with session_scope() as s:
        run = s.get(Run, run_id)
        run.status = "finished"


def test_reject_resets_target_and_downstream() -> None:
    run_id = _make_run()
    with session_scope() as s:
        for node in s.query(Node).filter(Node.run_id == run_id).all():
            node.status = "done"
    gate = request_gate(run_id, _node_id(run_id, "gate_requirement"))
    result = decide_gate(gate_id=gate["id"], action="reject", feedback="补充导出周报的验收标准",
                         target_node="requirement")
    assert result["status"] == "rejected"
    assert _status(run_id, "requirement") == "pending"
    assert _status(run_id, "design") == "pending"
    assert _status(run_id, "gate_requirement") == "pending"
    _finish(run_id)


def test_approve_marks_gate_done_and_run_running() -> None:
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))
    result = decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")
    assert result["status"] == "approved"
    assert _status(run_id, "gate_proposal") == "done"
    with session_scope() as s:
        assert s.get(Run, run_id).status == "running"
    _finish(run_id)


def test_escalation_approve_retries_node_instead_of_completing() -> None:
    run_id = _make_run()
    node_id = _node_id(run_id, "requirement")
    with session_scope() as s:
        node = s.get(Node, node_id)
        node.status = "waiting_human"
        node.config_json = {"feedback": "模型调用失败", "escalation": True}
    gate = request_gate(run_id, node_id, feedback="模型调用失败")
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")
    assert _status(run_id, "requirement") == "pending"
    _finish(run_id)


def test_reject_requires_feedback_and_target() -> None:
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_requirement"))
    try:
        decide_gate(gate_id=gate["id"], action="reject", target_node="requirement")
        raise AssertionError("expected GateError")
    except Exception as exc:  # GateError
        assert "反馈" in str(exc)
    _finish(run_id)


def test_second_request_for_the_same_node_reuses_the_open_gate() -> None:
    """同一节点反复失败时只能有一扇 open 门，新的失败原因写回同一扇门。"""
    run_id = _make_run()
    node_id = _node_id(run_id, "verify")
    first = request_gate(run_id, node_id, feedback="验证命令失败：exit code 5")
    second = request_gate(run_id, node_id, feedback="验证命令失败：exit code 5，NO TESTS RAN")
    assert second["id"] == first["id"]
    assert "NO TESTS RAN" in second["feedback"]
    with session_scope() as s:
        opens = s.query(Gate).filter(Gate.run_id == run_id, Gate.status == "open").all()
        assert len(opens) == 1
    _finish(run_id)


def test_gate_without_description_shows_the_failure_reason() -> None:
    """没有配置 description 的门（如 verify 失败转人工）要把失败原因显示出来。"""
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "verify"), feedback="验证命令失败：exit code 1")
    assert "验证命令失败" in gate["description"]
    _finish(run_id)


# ---------------- 门的身份：kind / meeting_id / payload ----------------
def test_request_gate_persists_kind_meeting_and_payload() -> None:
    """开门时传的类型、所属会议与材料要落库，payload 对外仍是同一份。"""
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"), feedback="模型判定失败",
                        kind="escalation", meeting_id=7, payload={"title": "x"})
    stored = get_gate(gate["id"])
    assert stored is not None
    assert stored["kind"] == "escalation"
    assert stored["meeting_id"] == 7
    assert stored["payload"] == {"title": "x"}
    assert stored["node_type"] == "HUMAN_GATE"
    _finish(run_id)


def test_request_gate_upgrades_the_open_gate_in_place() -> None:
    """同一节点先无类型开门、再带类型开门：刷新同一扇门，而不是新开一扇。"""
    run_id = _make_run()
    node_id = _node_id(run_id, "verify")
    first = request_gate(run_id, node_id, feedback="验证命令失败")
    assert first["kind"] == "" and first["payload"] == {}

    second = request_gate(run_id, node_id, feedback="验证命令失败", kind="escalation",
                          payload={"title": "升级为人确认"})
    assert second["id"] == first["id"]
    assert second["kind"] == "escalation"
    assert second["payload"] == {"title": "升级为人确认"}

    # 本次没传就不擦：同一扇门保持升级后的身份与材料
    third = request_gate(run_id, node_id, feedback="验证命令失败")
    assert third["id"] == first["id"] and third["kind"] == "escalation"
    with session_scope() as s:
        assert s.query(Gate).filter(Gate.run_id == run_id).count() == 1
    _finish(run_id)


def test_deciding_a_decided_gate_raises_a_conflict_carrying_the_gate() -> None:
    """二次决定抛 GateConflict：文案不变，另带上门现在的载荷。"""
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")

    with pytest.raises(GateConflict) as excinfo:
        decide_gate(gate_id=gate["id"], action="approve")

    assert str(excinfo.value) == "门已处理（当前状态 approved）"
    assert excinfo.value.gate["id"] == gate["id"]
    assert excinfo.value.gate["status"] == "approved"
    _finish(run_id)


def test_escalation_approve_keeps_the_human_feedback_for_the_retry() -> None:
    """失败转人工通过时，人手写的反馈要留给重试的模型看，升级标记同时清掉。"""
    run_id = _make_run()
    node_id = _node_id(run_id, "requirement")
    with session_scope() as s:
        node = s.get(Node, node_id)
        node.status = "waiting_human"
        node.config_json = {"escalation": True, "escalation_reason": "模型调用失败"}
    gate = request_gate(run_id, node_id, feedback="模型调用失败")

    decide_gate(gate_id=gate["id"], action="approve",
                feedback="先按现有接口做，导出下一版补", decided_by="tester")

    assert _status(run_id, "requirement") == "pending"
    with session_scope() as s:
        config = s.get(Node, node_id).config_json
    assert config["feedback"] == "先按现有接口做，导出下一版补"
    assert config["feedback_kind"] == "user"
    assert "escalation" not in config and "escalation_reason" not in config
    _finish(run_id)


def test_repeated_approve_over_the_api_answers_409(monkeypatch) -> None:
    """重复点击通过：第二次是 409 + already_decided，而不是含混的 400。"""
    monkeypatch.setattr(orchestrator, "kick", lambda run_id: None)
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))
    with TestClient(app) as client:
        first = client.post(f"/api/gates/{gate['id']}/approve", json={"decided_by": "tester"})
        assert first.status_code == 200, first.text
        again = client.post(f"/api/gates/{gate['id']}/approve", json={"decided_by": "tester"})

    assert again.status_code == 409, again.text
    detail = again.json()["detail"]
    assert detail["already_decided"] is True
    assert detail["message"] == "门已处理（当前状态 approved）"
    assert detail["gate"]["status"] == "approved"
    _finish(run_id)
