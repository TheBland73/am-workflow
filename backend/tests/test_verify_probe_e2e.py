"""``AM_VERIFY_PROBE`` 端到端：经过编排器、真跑探针命令、写 receipt、落门决定。

现有 ``test_verify_probe.py`` 只用手写 row 验判分纯函数；``e2e_demo.py`` 的 sdlc_v1
``verify`` 节点是 ``verify.command``（退出码门），不会走角色探针，所以开关的
``on`` / ``shadow`` 行为此前没有端到端路径真正触发。

这里用真实 run + 真实 ``orchestrator._run_node`` + 真实子进程探针补上这一层：
验收清单用受控夹具（一条 AC），探针执行的仍是真正的 pytest 子进程，receipt 落在
``runs/<id>/records/acceptance/AC-01.json``，确认点由 ``judge_gate`` 按三档阈值落定。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, Run, Workflow, new_run_id
from app.engine import acceptance, judge
from app.engine.events import load_events
from app.engine.orchestrator import orchestrator
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.engine.verification import probes
from app.llm.pool import ModelInfo

IDEA = "探针端到端：开关 AM_VERIFY_PROBE 真跑验收命令"
CASE = "tests/test_verify_probe.py::test_h1_fires_when_required_ac_has_no_probe"


def _manifest(*, expect_exit: int = 0, failing: bool = False) -> dict:
    """受控验收清单：探针要么跑一个真实的 pytest 用例，要么直接以 1 退出。"""
    root = Path(settings.base_dir)
    source = root / "backend" / acceptance.case_file(CASE)
    digest = acceptance.sha256_file(source)
    cmd = (
        [sys.executable, "-c", "raise SystemExit(1)"]
        if failing
        else [sys.executable, "-m", "pytest", CASE, "-q"]
    )
    return {
        "schema_version": 1,
        "template_key": "sdlc_v1",
        "version": 1,
        "requirements": [{"id": "R1", "title": "探针验收"}],
        "acceptance_cases": [{
            "ac_id": "AC-01",
            "required": True,
            "requirement": "R1",
            "title": "探针端到端",
            "given": "有可执行的验收命令",
            "when": "VERIFY 链路判定验收门",
            "then": "按退出码与 junit 给出结论",
            "probe": {
                "cmd": cmd,
                "cwd": "backend",
                "timeout_s": 120,
                "expect_exit": expect_exit,
            },
            "cases": [{"case": CASE, "sha256": digest}],
            "evidence": ["exit_code", "duration_ms"],
        }],
    }


def _make_run() -> str:
    """真实 run + sdlc_v1 节点；gate_accept 配成模型判定，并允许驳回退回 verify。"""
    init_db()
    seed_defaults()
    definition = workflow_definition("sdlc_v1")
    run_id = new_run_id()
    with session_scope() as s:
        workflow = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        s.add(Run(
            id=run_id, workflow_id=workflow.id, status="running", idea_text=IDEA,
            config_json={"automation": {"checkpoints": {"gate_accept": "model"}}},
        ))
        s.flush()
    instantiate_nodes(run_id, definition)
    with session_scope() as s:
        node = (s.query(Node)
                .filter(Node.run_id == run_id, Node.node_key == "gate_accept").one())
        config = dict(node.config_json or {})
        config["reject_target"] = "verify"
        node.config_json = config
    return run_id


def _run_gate(run_id: str) -> None:
    _, nodes = orchestrator._load(run_id)
    node = next(item for item in nodes if item["node_key"] == "gate_accept")
    asyncio.run(orchestrator._run_node(run_id, node))


def _latest_gate(run_id: str) -> dict:
    with session_scope() as s:
        row = (s.query(Gate).filter(Gate.run_id == run_id)
               .order_by(Gate.id.desc()).first())
        assert row is not None, "确认点没有落库"
        return {"status": row.status, "decided_by": row.decided_by,
                "decision": dict(row.decision_json or {})}


def _node_status(run_id: str, key: str) -> str:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().status


@pytest.fixture()
def manifest_stub(monkeypatch):
    def install(manifest: dict) -> None:
        monkeypatch.setattr(acceptance, "load_manifest", lambda *args, **kwargs: (manifest, []))
    return install


@pytest.fixture()
def judge_model(monkeypatch):
    """判定入口先要有一个裁决模型；on 模式的结论由探针给出，不会真的调用它。"""
    model = ModelInfo(id=1, provider_id=1, model_name="mock-judge",
                      display_name="Mock Judge")
    monkeypatch.setattr(judge, "pick_judge_model", lambda *args, **kwargs: model)
    return model


def test_probe_on_executes_and_approves_gate(monkeypatch, manifest_stub, judge_model) -> None:
    """on：子进程真跑 pytest，receipt 落盘，硬门全过 → 程序直接放行确认点。"""
    monkeypatch.setattr(settings, "verify_probe", "on")
    manifest_stub(_manifest())
    run_id = _make_run()

    _run_gate(run_id)

    receipt = probes.read_receipt(run_id, "AC-01")
    assert receipt is not None, "on 模式没有执行探针、没有写 receipt"
    assert receipt["status"] == "passed"
    assert receipt["exit_code"] == 0
    assert receipt["collected"] == 1
    for field in ("cmd", "cwd", "exit_code", "duration_ms", "ac_ids", "sha256"):
        assert receipt.get(field) not in (None, "", [], {}), field

    gate = _latest_gate(run_id)
    assert gate["status"] == "approved"
    assert gate["decided_by"] == "program"
    score = gate["decision"]["score"]
    assert score["hard_failed"] == []
    assert score["tier"] == "PASS"
    assert _node_status(run_id, "gate_accept") == "done"


def test_probe_on_hard_failure_rejects_gate(monkeypatch, manifest_stub, judge_model) -> None:
    """on：探针退出码非 0 → H2 封顶 49 分，程序驳回确认点并退回 verify。"""
    monkeypatch.setattr(settings, "verify_probe", "on")
    manifest_stub(_manifest(failing=True))
    run_id = _make_run()

    _run_gate(run_id)

    receipt = probes.read_receipt(run_id, "AC-01")
    assert receipt is not None and receipt["status"] == "failed"
    assert receipt["exit_code"] == 1

    gate = _latest_gate(run_id)
    assert gate["status"] == "rejected"
    assert gate["decided_by"] == "program"
    score = gate["decision"]["score"]
    assert "H2" in score["hard_failed"]
    assert score["total"] <= 49
    assert gate["decision"]["target_node"] == "verify"
    assert _node_status(run_id, "gate_accept") == "pending"


def test_probe_shadow_scores_without_executing_or_blocking(
    monkeypatch, manifest_stub, judge_model,
) -> None:
    """shadow（默认）：只算分不跑命令、不拦门，判定仍回到模型/人工原路径。"""
    monkeypatch.setattr(settings, "verify_probe", "shadow")
    manifest_stub(_manifest())

    async def _fake_run_agent(**kwargs):
        tag = "verdict" if "gate_verdict" in (kwargs.get("user_prompt") or "") else "points"
        reply = '{"verdict": "abstain"}' if tag == "verdict" else '{"points": []}'
        return SimpleNamespace(content=reply)

    monkeypatch.setattr(judge, "run_agent", _fake_run_agent)

    run_id = _make_run()
    _run_gate(run_id)

    assert probes.read_receipt(run_id, "AC-01") is None, "shadow 不应执行探针"
    gate = _latest_gate(run_id)
    assert gate["status"] == "open"
    assert _node_status(run_id, "gate_accept") == "waiting_human"
    logs = [event["payload"].get("message") or ""
            for event in load_events(run_id) if event["type"] == "node_log"]
    assert any("验收判分（shadow）" in message for message in logs), logs
