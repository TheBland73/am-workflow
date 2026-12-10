"""重试/超时矩阵与补偿门（S14 · 02 C8）。

验收口径见 `docs/refactor/plans/02-运行规范控制.md` §⑤ 第 14–15 条。
"""

from __future__ import annotations

import asyncio

import pytest

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Event, Gate, Node, Run, Workflow, new_run_id
from app.engine.events import emit as real_emit
from app.engine.gates import request_gate
from app.engine.orchestrator import Orchestrator, orchestrator
from app.engine.templates import seed_defaults

IDEA = "给小团队做一个反馈收集工具"


def _make_run(node_type: str, node_key: str = "gate_accept") -> tuple[str, int]:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text=IDEA)
        s.add(run)
        s.flush()
        run_id = run.id
        node = Node(run_id=run_id, node_key=node_key, type=node_type,
                    name="人工验收", phase="execution", status="running",
                    max_attempts=3, config_json={}, order_index=0)
        s.add(node)
        s.flush()
        node_id = node.id
    return run_id, node_id


@pytest.fixture(autouse=True)
def _silent_emit(monkeypatch):
    async def no_emit(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr("app.engine.orchestrator.emit", no_emit)


def test_human_gate_is_never_retried(monkeypatch) -> None:
    """矩阵开启后 HUMAN_GATE 的预算是 0：失败直接转人工，不自动重试。"""
    monkeypatch.setattr(settings, "retry_matrix", "on")
    run_id, node_id = _make_run("HUMAN_GATE")
    _, nodes = orchestrator._load(run_id)
    node = next(item for item in nodes if item["id"] == node_id)

    asyncio.run(orchestrator._handle_failure(run_id, node, 0, 1, "验收确认超时", False))

    with session_scope() as s:
        assert s.get(Node, node_id).status == "waiting_human"
        assert s.query(Gate).filter(Gate.node_id == node_id,
                                    Gate.status == "open").count() == 1
        assert s.get(Run, run_id).status == "waiting_human"


def test_dispatch_failure_opens_compensation_gate(monkeypatch) -> None:
    """派发失败不丢人的决定：门保持开着，连续 2 次失败进入降级模式。"""
    monkeypatch.setattr(settings, "gate_ledger", "off")
    # 本用例要断言 gate_degraded 事件，覆盖 autouse 的静默桩。
    monkeypatch.setattr("app.engine.orchestrator.emit", real_emit)
    run_id, node_id = _make_run("HUMAN_GATE")
    gate = request_gate(run_id, node_id)

    def boom(**kwargs):
        raise RuntimeError("dispatch exploded")

    monkeypatch.setattr("app.engine.orchestrator.gates._decide_gate", boom)

    with pytest.raises(RuntimeError):
        asyncio.run(orchestrator.decide_gate(gate_id=gate["id"], action="approve"))
    with session_scope() as s:
        row = s.get(Gate, gate["id"])
        assert row.status == "open"
        assert str(row.feedback or "").startswith("decision_dispatch_failed:")
        assert s.get(Node, node_id).status == "waiting_human"
        assert s.get(Run, run_id).status == "waiting_human"

    with pytest.raises(RuntimeError):
        asyncio.run(orchestrator.decide_gate(gate_id=gate["id"], action="approve"))
    with session_scope() as s:
        control = dict((s.get(Run, run_id).config_json or {}).get("control") or {})
        assert control.get("gate_degraded") is True
        events = [row.type for row in s.query(Event).filter(Event.run_id == run_id).all()]
    assert "gate_degraded" in events
    assert Orchestrator()._gate_degraded(run_id) is True
