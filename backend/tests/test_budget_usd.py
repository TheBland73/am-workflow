"""美元预算轨（S18 · 03 R9）：单价累加、超限开扩展门、批准追加、拒绝收口。"""
from __future__ import annotations

import asyncio

import pytest

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import (
    Event,
    Gate,
    ModelEntry,
    Node,
    NodeAttempt,
    ProviderConfig,
    Run,
    Workflow,
    new_run_id,
)
from app.engine.orchestrator import orchestrator
from app.engine.templates import seed_defaults
from app.engine.usage import (
    BudgetExtensionRequiredError,
    add_attempt_usage,
    consume_run_budget,
    run_usage,
)
from app.llm.types import Usage


def _setup() -> tuple[str, int, int, int]:
    init_db()
    seed_defaults()
    with session_scope() as s:
        provider = ProviderConfig(name=f"美元预算-{new_run_id()}", protocol="openai_chat",
                                  base_url="http://127.0.0.1:9/v1")
        s.add(provider)
        s.flush()
        model = ModelEntry(provider_id=provider.id, model_name="pricey",
                           price_in=1_000.0, price_out=0.0)   # $1000 / 百万 token
        s.add(model)
        workflow = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  budget_tokens=10_000_000, budget_usd=0.01)
        s.add(run)
        s.flush()
        node = Node(node_key="dev_usd", type="AGENT", name="dev", run_id=run.id,
                    status="running")
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return run.id, node.id, attempt.id, model.id


def _run_status(run_id: str) -> str:
    with session_scope() as s:
        return s.get(Run, run_id).status


@pytest.fixture(autouse=True)
def _pin_default_budget_off(monkeypatch):
    """本文件默认按 ``AM_BUDGET_USD`` 未开启的语义断言；需要开的用例自行 monkeypatch。

    外部环境把开关打开时（例如灰度续跑），不应把「默认关」的断言变成 True。
    """
    monkeypatch.setattr(settings, "budget_usd_enabled", False)


def test_attempt_usage_accumulates_usd_by_price() -> None:
    _run_id, _node_id, attempt_id, model_id = _setup()
    add_attempt_usage(attempt_id, Usage(input_tokens=2_000), model_id=model_id)
    with session_scope() as s:
        assert s.get(NodeAttempt, attempt_id).usd == pytest.approx(2.0)


def test_estimated_usage_does_not_charge_usd() -> None:
    _run_id, _node_id, attempt_id, model_id = _setup()
    add_attempt_usage(attempt_id, Usage(input_tokens=2_000, estimated=True), model_id=model_id)
    with session_scope() as s:
        assert s.get(NodeAttempt, attempt_id).usd == 0


def test_over_budget_raises_extension_required(monkeypatch) -> None:
    run_id, _node_id, attempt_id, model_id = _setup()
    monkeypatch.setattr(settings, "budget_usd_enabled", True)
    add_attempt_usage(attempt_id, Usage(input_tokens=20_000), model_id=model_id)

    with pytest.raises(BudgetExtensionRequiredError) as caught:
        consume_run_budget(run_id, Usage(input_tokens=1))
    payload = caught.value.payload
    assert payload["used_usd"] == pytest.approx(20.0)
    assert payload["limit_usd"] == pytest.approx(0.01)
    assert payload["requested_extra"] > 0


def test_usage_report_includes_usd_track() -> None:
    run_id, _node_id, attempt_id, model_id = _setup()
    add_attempt_usage(attempt_id, Usage(input_tokens=100), model_id=model_id)
    usage = run_usage(run_id)
    assert usage["used_usd"] == pytest.approx(0.1)
    assert usage["budget_usd"] == pytest.approx(0.01)
    assert usage["usd_enabled"] is False      # AM_BUDGET_USD 默认关


def test_budget_extension_gate_then_approve_adds_budget(monkeypatch) -> None:
    run_id, node_id, attempt_id, _model_id = _setup()
    monkeypatch.setattr(orchestrator, "kick", lambda _run_id: None)
    exc = BudgetExtensionRequiredError({
        "used_tokens": 20_000, "limit_tokens": 1_000_000,
        "used_usd": 20.0, "limit_usd": 0.01, "requested_extra": 0.01,
    })
    node = {"id": node_id, "node_key": "dev_usd", "type": "AGENT", "config": {}}
    gate = asyncio.run(orchestrator._open_budget_extension(run_id, node, attempt_id, exc))

    assert _run_status(run_id) == "waiting_human"
    with session_scope() as s:
        row = s.get(Gate, gate["id"])
        assert row.status == "open"
        assert row.kind == "budget_extension"
        assert row.payload_json["used_usd"] == pytest.approx(20.0)
        assert row.requested_actions == ["approve", "reject", "abort"]

    result = asyncio.run(orchestrator.decide_gate(
        gate_id=gate["id"], action="approve", decided_by="tester",
        data={"requested_extra": 0.05}))
    assert result["status"] == "approved"
    with session_scope() as s:
        run = s.get(Run, run_id)
        assert run.budget_usd == pytest.approx(0.06)
        assert s.get(Node, node_id).status == "pending"
        assert s.query(Event).filter(Event.run_id == run_id,
                                     Event.type == "budget_extended").count() == 1


def test_budget_extension_reject_fails_run() -> None:
    run_id, node_id, _attempt_id, _model_id = _setup()
    asyncio.run(orchestrator._settle_budget_extension(
        run_id=run_id, gate_id=1, node_id=node_id, action="reject",
        data={}, payload={}))
    assert _run_status(run_id) == "failed"
    with session_scope() as s:
        assert s.get(Node, node_id).status == "failed"
