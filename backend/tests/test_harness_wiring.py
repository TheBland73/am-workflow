"""执行接线：AM_HARNESS 选到非 legacy 内核时，调度与门裁决改走 harness_bridge。

不装真 langgraph：所有用例只打桩 ``harness_bridge`` 的入口，检查两件事——翻译得对不对
（NodeContext → NodeInvocation → 后端 result）和 legacy 路径是否一次都不碰桥。
契约包按仓库内路径兜底引入，不依赖 ``pip install -e packages/py/*`` 是否做过。
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Node, NodeAttempt, Run, Workflow, new_run_id
from app.engine import harness_adapter, harness_bridge
from app.engine import orchestrator as orch_mod
from app.engine.gates import request_gate
from app.engine.orchestrator import Orchestrator
from app.engine.runners import NodeContext
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition


def _contracts() -> Any:
    """取 am_contracts.harness；没装过 editable 包时按仓库内路径补一下 sys.path。"""
    src = Path(__file__).resolve().parents[2] / "packages" / "py" / "contracts" / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
    import am_contracts.harness as contract

    return contract


contract = _contracts()


def _make_run(specs: list[dict]) -> str:
    """建一个 running 的 run，并把节点表换成这几条（依赖、配置都可控）。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="接线测试"))
    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))
    with session_scope() as s:
        s.query(Node).filter(Node.run_id == run_id).delete()
        for index, spec in enumerate(specs):
            s.add(Node(
                run_id=run_id, node_key=spec.get("key", f"n{index}"),
                type=spec.get("type", "AGENT"), name=spec.get("name", f"节点{index}"),
                phase="test", status=spec.get("status", "pending"), deps_json=[],
                wave=1, max_attempts=spec.get("max_attempts", 1),
                config_json=spec.get("config", {}), order_index=index,
            ))
    return run_id


def _node(run_id: str, key: str) -> Node:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()


def _attempts(node_id: int) -> list[NodeAttempt]:
    with session_scope() as s:
        return (s.query(NodeAttempt).filter(NodeAttempt.node_id == node_id)
                .order_by(NodeAttempt.attempt_no.asc()).all())


def _patch_name(monkeypatch, name: str) -> None:
    monkeypatch.setattr(harness_bridge, "harness_name_for_run", lambda _rid: name)


# ---------------- ① 执行分派 ----------------
def test_dispatch_sends_contract_invocation(monkeypatch) -> None:
    calls: list = []

    async def fake_execute(call):
        calls.append(call)
        return contract.NodeResult(status=contract.NodeStatus.DONE, summary="需求写完了",
                                   artifact_kind="proposal", artifact_version=3, tokens=42)

    _patch_name(monkeypatch, "langgraph")
    monkeypatch.setattr(harness_bridge, "execute", fake_execute)
    run_id = _make_run([{"key": "requirement", "name": "需求分析",
                         "config": {"feedback": "上一轮不合格", "type_key": "gate.review"}}])

    asyncio.run(Orchestrator()._loop(run_id))

    assert len(calls) == 1, "非 legacy 内核必须走桥，且只跑一次"
    call = calls[0]
    assert call.run_id == run_id
    assert (call.node_key, call.type, call.type_key) == ("requirement", "AGENT", "gate.review")
    assert call.attempt_no == 1 and call.attempt_id > 0
    assert call.feedback == "上一轮不合格"
    assert call.config == {"feedback": "上一轮不合格", "type_key": "gate.review"}
    assert call.extra["node_type"] == "AGENT"  # ctx 装不下的东西进 extra
    assert _node(run_id, "requirement").status == "done"
    assert _attempts(_node(run_id, "requirement").id)[-1].status == "done"


# ---------------- ② 失败折叠 ----------------
def test_failed_result_folds_to_backend_failure(monkeypatch) -> None:
    async def fake_execute(_call):
        return contract.NodeResult(status=contract.NodeStatus.FAILED, summary="模型挂了",
                                   reason_code="model_error", error="provider 掉线")

    _patch_name(monkeypatch, "langgraph")
    monkeypatch.setattr(harness_bridge, "execute", fake_execute)
    run_id = _make_run([{"key": "design"}])

    asyncio.run(Orchestrator()._loop(run_id))

    node = _node(run_id, "design")
    attempt = _attempts(node.id)[-1]
    assert attempt.status == "failed", "NodeResult(failed) 要落成失败的 attempt"
    assert "provider 掉线" in (attempt.error or "")
    # 失败原因码挂在折出来的异常上，再交给既有的 classify_failure / 转人工链路
    with pytest.raises(harness_adapter.HarnessNodeFailureError) as caught:
        harness_adapter.from_result(
            contract.NodeResult(status=contract.NodeStatus.FAILED, error="x",
                                reason_code="model_error"))
    assert caught.value.reason_code == "model_error"
    assert caught.value.fatal is False
    # 与 legacy 一致：不可重试的失败转人工（门开着），而不是把节点直接判死
    assert node.status == "waiting_human"
    with session_scope() as s:
        assert s.get(Run, run_id).status == "waiting_human"


def test_cancelled_result_is_fatal() -> None:
    with pytest.raises(harness_adapter.HarnessNodeFailureError) as caught:
        harness_adapter.from_result(
            contract.NodeResult(status=contract.NodeStatus.CANCELLED, error="被取消"))
    assert caught.value.fatal is True


# ---------------- ③ legacy 一次都不碰桥 ----------------
def test_legacy_name_never_touches_bridge(monkeypatch) -> None:
    ran: list[str] = []

    async def forbidden_execute(_call):
        raise AssertionError("legacy 路径不该走桥")

    async def forbidden_resume(_run_id, _decision):
        raise AssertionError("legacy 路径不该回放门")

    async def fake_execute_node(ctx):
        ran.append(ctx.node_key)
        return {"summary": "legacy 跑完"}

    _patch_name(monkeypatch, "legacy")
    monkeypatch.setattr(harness_bridge, "execute", forbidden_execute)
    monkeypatch.setattr(harness_bridge, "resume", forbidden_resume)
    monkeypatch.setattr(orch_mod, "execute_node", fake_execute_node)
    run_id = _make_run([{"key": "requirement"}])

    asyncio.run(Orchestrator()._loop(run_id))

    assert ran == ["requirement"], "legacy 分支仍然是包级 execute_node（16 处打桩点）"
    assert _node(run_id, "requirement").status == "done"


# ---------------- ④⑤ 门裁决回放 ----------------
def _gate_run(monkeypatch, resume) -> tuple[str, dict]:
    _patch_name(monkeypatch, "langgraph")
    monkeypatch.setattr(harness_bridge, "resume", resume)
    monkeypatch.setattr(orch_mod.orchestrator, "kick", lambda _run_id: None)
    run_id = _make_run([{"key": "gate_requirement", "type": "AGENT"}])
    node_id = _node(run_id, "gate_requirement").id
    with session_scope() as s:
        s.get(Node, node_id).status = "waiting_human"
    return run_id, request_gate(run_id, node_id)


def test_gate_decision_replayed_to_bridge(monkeypatch) -> None:
    seen: list[tuple[str, Any]] = []

    async def fake_resume(run_id, decision):
        seen.append((run_id, decision))

    run_id, gate = _gate_run(monkeypatch, fake_resume)
    result = asyncio.run(orch_mod.orchestrator.decide_gate(
        gate_id=gate["id"], action="approve", feedback="可以",
        artifact_kind="proposal", artifact_body="新正文"))

    assert result["status"] == "approved"
    assert len(seen) == 1
    got_run, decision = seen[0]
    assert got_run == run_id
    assert (decision.gate_id, decision.action) == (gate["id"], "approve")
    assert decision.feedback == "可以"
    assert decision.edited_body == "新正文"
    assert decision.artifact_kind == "proposal"


def test_gate_replay_failure_only_warns(monkeypatch, caplog) -> None:
    async def broken_resume(_run_id, _decision):
        raise RuntimeError("内核实例丢了")

    run_id, gate = _gate_run(monkeypatch, broken_resume)
    with caplog.at_level(logging.WARNING, logger="am-workflow.harness"):
        result = asyncio.run(orch_mod.orchestrator.decide_gate(
            gate_id=gate["id"], action="approve"))

    assert result["status"] == "approved", "桥出错不能影响门的裁决结果"
    assert "回放门的决定给执行内核失败" in caplog.text
    with session_scope() as s:
        assert s.get(Run, run_id).status == "running"


# ---------------- ⑥ 终态清理 ----------------
def test_terminal_run_forgets_harness_once(monkeypatch) -> None:
    forgotten: list[str] = []
    _patch_name(monkeypatch, "legacy")
    monkeypatch.setattr(harness_bridge, "forget", forgotten.append)

    async def fake_execute_node(_ctx):
        return {"summary": "ok"}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute_node)
    run_id = _make_run([{"key": "requirement"}])

    asyncio.run(Orchestrator()._loop(run_id))
    assert forgotten == [run_id]
    asyncio.run(Orchestrator()._finish(run_id))  # 已经终态：不重复清理
    assert forgotten == [run_id]


# ---------------- ⑦ 选路抛错回落 legacy ----------------
def test_harness_name_error_falls_back_to_legacy(monkeypatch) -> None:
    def boom(_run_id):
        raise RuntimeError("注册表读不到")

    touched: list = []

    async def fake_execute(call):
        touched.append(call)

    async def fake_execute_node(_ctx):
        return {"summary": "legacy 兜底"}

    monkeypatch.setattr(harness_bridge, "harness_name_for_run", boom)
    monkeypatch.setattr(harness_bridge, "execute", fake_execute)
    monkeypatch.setattr(orch_mod, "execute_node", fake_execute_node)
    run_id = _make_run([{"key": "requirement"}])

    asyncio.run(Orchestrator()._loop(run_id))

    assert harness_adapter.harness_name(run_id) == "legacy"
    assert touched == []
    assert _node(run_id, "requirement").status == "done"


# ---------------- ⑧ 字段映射往返 ----------------
def test_adapter_round_trip_mapping() -> None:
    ctx = NodeContext(
        run_id="run-x", node_id=7, node_key="requirement", type="AGENT",
        name="需求分析", phase="requirement", config={"temperature": 0.2},
        assignee={"role": "pm"}, attempt_id=11, attempt_no=2,
        feedback="再补一版", idea="做个工具", type_key="agent.pm",
    )
    invocation = harness_adapter.to_invocation(ctx)
    assert (invocation.run_id, invocation.node_id, invocation.node_key) == (
        "run-x", 7, "requirement")
    assert (invocation.type, invocation.type_key) == ("AGENT", "agent.pm")
    assert (invocation.name, invocation.phase) == ("需求分析", "requirement")
    assert (invocation.attempt_id, invocation.attempt_no) == (11, 2)
    assert (invocation.feedback, invocation.idea) == ("再补一版", "做个工具")
    assert invocation.config == {"temperature": 0.2}
    assert invocation.assignee == {"role": "pm"}
    assert invocation.extra["node_type"] == "AGENT"

    folded = harness_adapter.from_result(contract.NodeResult(
        status=contract.NodeStatus.DONE, summary="好了", artifact_kind="proposal",
        artifact_version=4, tokens=9))
    assert folded == {"summary": "好了", "tokens": 9,
                      "artifact": "proposal", "artifact_version": 4}
    assert harness_adapter.from_result(
        contract.NodeResult(status=contract.NodeStatus.WAITING_HUMAN, summary="等人")
    )["suspended"] is True
