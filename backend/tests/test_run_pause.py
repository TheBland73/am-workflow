"""运行级暂停/继续：状态流转、事件、以及「只在节点边界生效」。"""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine import orchestrator as orch_mod
from app.engine import runners as runners_mod
from app.engine.orchestrator import Orchestrator, orchestrator
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.main import app

IDEA = "给小团队做一个反馈收集工具"


def _client(monkeypatch) -> TestClient:
    init_db()
    seed_defaults()
    # 不真正起调度协程：暂停位靠读库，测试里手写状态即可
    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)
    return TestClient(app)


def _status(run_id: str) -> str:
    with session_scope() as s:
        return s.get(Run, run_id).status


def _set_status(run_id: str, status: str) -> None:
    with session_scope() as s:
        s.get(Run, run_id).status = status


def _new_run(status: str = "running") -> str:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status=status, idea_text="暂停位测试"))
    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))
    return run_id


def _replace_nodes(run_id: str, specs: list[dict]) -> None:
    with session_scope() as s:
        s.query(Node).filter(Node.run_id == run_id).delete()
        for index, spec in enumerate(specs):
            s.add(Node(
                run_id=run_id, node_key=spec.get("key", f"n{index}"),
                type=spec.get("type", "AGENT"), name=spec.get("name", f"节点{index}"),
                phase="test", status="pending", deps_json=spec.get("deps", []),
                wave=spec.get("wave", 1), max_attempts=spec.get("max_attempts", 1),
                config_json=spec.get("config", {}), order_index=index,
            ))


def _node(run_id: str, key: str) -> Node:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()


# ---------------- 接口 ----------------
def test_pause_and_resume_flip_run_status(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        created = client.post("/api/runs", json={"idea": IDEA})
        assert created.status_code == 201, created.text
        run_id = created.json()["run"]["id"]

        # created 状态不许暂停
        early = client.post(f"/api/runs/{run_id}/pause")
        assert early.status_code == 409, early.text
        assert "当前状态" in early.json()["detail"]

        _set_status(run_id, "running")
        paused = client.post(f"/api/runs/{run_id}/pause")
        assert paused.status_code == 200, paused.text
        assert paused.json() == {"id": run_id, "status": "paused"}
        assert _status(run_id) == "paused"

        # 重复暂停是冲突而不是静默成功
        assert client.post(f"/api/runs/{run_id}/pause").status_code == 409

        resumed = client.post(f"/api/runs/{run_id}/resume")
        assert resumed.status_code == 200, resumed.text
        assert resumed.json() == {"id": run_id, "status": "running"}
        assert _status(run_id) == "running"
        assert client.post(f"/api/runs/{run_id}/resume").status_code == 409

        events = client.get(f"/api/runs/{run_id}/events/history").json()["items"]
        types = [item["type"] for item in events]
        assert types.count("run_paused") == 1
        assert types.count("run_resumed") == 1


def test_pause_unknown_run_is_404(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        assert client.post("/api/runs/run_missing/pause").status_code == 404
        assert client.post("/api/runs/run_missing/resume").status_code == 404


# ---------------- 调度器 ----------------
def test_paused_run_stops_before_starting_a_batch(monkeypatch) -> None:
    """暂停期间一个节点都不起：节点边界判定在 ready/起批之前。"""
    run_id = _new_run(status="paused")
    _replace_nodes(run_id, [{"key": "job1"}, {"key": "job2"}])
    monkeypatch.setattr(orch_mod, "PAUSE_POLL_S", 0.02)
    calls: list[str] = []

    async def fake_execute(ctx):
        calls.append(ctx.node_key)
        return {"ok": True}

    monkeypatch.setattr(runners_mod, "execute_node", fake_execute)

    async def scenario() -> None:
        async def un_pause_later() -> None:
            await asyncio.sleep(0.05)
            _set_status(run_id, "stopped")

        await asyncio.wait_for(
            asyncio.gather(Orchestrator()._loop(run_id), un_pause_later()), timeout=5
        )

    asyncio.run(scenario())

    assert calls == []
    assert _node(run_id, "job1").status == "pending"
    assert _node(run_id, "job2").status == "pending"


def test_pause_takes_effect_at_node_boundary(monkeypatch) -> None:
    """暂停是在节点边界生效的：正在跑的节点跑完，暂停后不再起新批。"""
    run_id = _new_run(status="running")
    _replace_nodes(run_id, [
        {"key": "job1", "wave": 1},
        {"key": "job2", "wave": 2, "deps": ["job1"]},
    ])
    monkeypatch.setattr(orch_mod, "PAUSE_POLL_S", 0.02)
    calls: list[str] = []

    async def fake_execute(ctx):
        calls.append(ctx.node_key)
        _set_status(run_id, "paused")     # 节点跑到一半，用户点了暂停
        await asyncio.sleep(0.05)
        return {"ok": True}

    monkeypatch.setattr(runners_mod, "execute_node", fake_execute)

    async def scenario() -> None:
        async def finish_later() -> None:
            await asyncio.sleep(0.20)
            _set_status(run_id, "stopped")

        await asyncio.wait_for(
            asyncio.gather(Orchestrator()._loop(run_id), finish_later()), timeout=5
        )

    asyncio.run(scenario())

    assert calls == ["job1"]                        # 没起第二个节点
    assert _node(run_id, "job1").status == "done"   # 正在跑的节点照常跑完
    assert _node(run_id, "job2").status == "pending"


def test_pause_survives_batch_bookkeeping(monkeypatch) -> None:
    """批次收尾写 running / waiting_human 不能把 paused 抹掉。"""
    run_id = _new_run(status="paused")
    orchestrator._set_run(run_id, status="running")
    assert _status(run_id) == "paused"

    orchestrator._set_run(run_id, status="waiting_human")
    assert _status(run_id) == "paused"

    # 终止态仍然照写：失败的 run 不该永远挂着「暂停」
    orchestrator._set_run(run_id, status="failed")
    assert _status(run_id) == "failed"
