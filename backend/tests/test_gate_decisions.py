"""门的决策账本：幂等重放、哈希稳定、陈旧目标（S13 · 02 C1/C2）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.artifacts.store import write_artifact
from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Gate, GateDecision, Node, Run, Workflow, new_run_id
from app.engine import gate_ledger
from app.engine.gates import decide_gate, request_gate
from app.engine.orchestrator import orchestrator
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.main import app

IDEA = "给小团队做一个反馈收集工具"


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
    return run_id


def _node_id(run_id: str, key: str) -> int:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().id


def _decision_count(run_id: str) -> int:
    with session_scope() as s:
        return s.query(GateDecision).filter(GateDecision.run_id == run_id).count()


@pytest.fixture(autouse=True)
def _ledger_on(monkeypatch):
    monkeypatch.setattr(settings, "gate_ledger", "on")


def test_duplicate_submit_returns_same_decision() -> None:
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))

    first = decide_gate(gate_id=gate["id"], action="approve", decided_by="tester",
                        idempotency_key="idem-1")
    second = decide_gate(gate_id=gate["id"], action="approve", decided_by="tester",
                         idempotency_key="idem-1")

    assert not first.get("replay")
    assert second["replay"] is True
    assert second["status"] == "approved"
    assert _decision_count(run_id) == 1
    with session_scope() as s:
        assert s.get(Node, _node_id(run_id, "gate_proposal")).status == "done"


def test_target_hash_stable_across_restart() -> None:
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))
    with session_scope() as s:
        row = s.get(Gate, gate["id"])
        first = gate_ledger.gate_target_hash(s, row)
    with session_scope() as s:
        row = s.get(Gate, gate["id"])
        second = gate_ledger.gate_target_hash(s, row)
    assert first == second
    assert len(first) == 64


def test_replay_rejects_stale_target() -> None:
    run_id = _make_run()
    write_artifact(run_id, "proposal", "# 建设方案\n\n第一版\n")
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))

    # 门打开之后工件又改了一版：旧决策单的锚点失效。
    write_artifact(run_id, "proposal", "# 建设方案\n\n第二版\n")
    with pytest.raises(gate_ledger.GateConflictError) as caught:
        decide_gate(gate_id=gate["id"], action="approve", decided_by="tester",
                    idempotency_key="idem-stale")
    assert caught.value.code == "stale_target"
    assert _decision_count(run_id) == 0


def test_ledger_off_writes_no_rows(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gate_ledger", "off")
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")
    assert _decision_count(run_id) == 0


def test_reopen_gate_preserves_checkpoint_kind(monkeypatch) -> None:
    """重开会议内确认点必须带回 kind，否则新门会被当成普通工件门。"""
    monkeypatch.setattr(orchestrator, "kick", lambda run_id: None)
    run_id = _make_run()
    node_id = _node_id(run_id, "discuss")
    with session_scope() as s:
        gate = Gate(run_id=run_id, node_id=node_id, status="approved", kind="clarify",
                    decision_json={"action": "approve"})
        s.add(gate)
        s.flush()
        gate_id = gate.id

    with TestClient(app) as client:
        response = client.post(f"/api/gates/{gate_id}/reopen")

    assert response.status_code == 200
    new_id = response.json()["gate"]["id"]
    with session_scope() as s:
        row = s.get(Gate, new_id)
        assert row.status == "open"
        assert row.kind == "clarify"


def test_control_endpoints_write_config_and_export(monkeypatch) -> None:
    monkeypatch.setattr(orchestrator, "kick", lambda run_id: None)
    run_id = _make_run()
    with TestClient(app) as client:
        mode = client.post(f"/api/runs/{run_id}/gate-mode", json={"mode": "human"})
        nudge = client.post(f"/api/runs/{run_id}/nudge")
        evidence = client.get(f"/api/runs/{run_id}/evidence")

    assert mode.status_code == 200
    assert nudge.json()["nudged"] is True
    payload = evidence.json()
    assert payload["run_id"] == run_id
    assert {"gates", "decisions", "receipts"} <= set(payload)
    with session_scope() as s:
        assert s.get(Run, run_id).config_json["control"]["gate_mode"] == "human"


def test_decisions_endpoint_replays_instead_of_500(monkeypatch) -> None:
    """同一 Idempotency-Key 从 HTTP 提交两次：第二次 replay，而不是「门已处理」。"""
    monkeypatch.setattr(orchestrator, "kick", lambda run_id: None)
    run_id = _make_run()
    gate = request_gate(run_id, _node_id(run_id, "gate_proposal"))
    payload = {"action": "noop_ack", "decided_by": "tester", "idempotency_key": "http-1"}

    with TestClient(app) as client:
        first = client.post(f"/api/gates/{gate['id']}/decisions", json=payload)
        second = client.post(f"/api/gates/{gate['id']}/decisions", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["replay"] is True
    assert _decision_count(run_id) == 1
