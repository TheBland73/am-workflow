"""角色驱动编排：人工门、block/rework 回流、restore_to 作废下游。

这里测的是**编排器和角色层的接缝**，不是角色本身：
- 人工节点由 `RoleSpec.human` 决定，不再由 `Node.type == "HUMAN_GATE"` 决定；
- `block` / `rework` 的 targets 要真的落到节点与下游；
- `restore_to` 要把目标与下游作废回 pending，且回滚节点自身不重跑。
"""
from __future__ import annotations

import asyncio

from app.db.base import session_scope
from app.db.models import Gate, Node, Run, Task, Workflow, new_run_id
from app.engine import orchestrator as orch_mod
from app.engine.events import load_events
from app.engine.orchestrator import Orchestrator


def _new_run() -> str:
    from app.db.base import init_db
    from app.engine.templates import seed_defaults

    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="role graph"))
        s.add_all([
            Task(run_id=run_id, task_uid="T1", title="Task one", deps_json=[],
                 design_section="", test_cases_json=[], wave=1, status="done",
                 node_key="dev_T1", assignee_json={"role": "dev"}),
            Task(run_id=run_id, task_uid="T2", title="Task two", deps_json=["T1"],
                 design_section="", test_cases_json=[], wave=2, status="done",
                 node_key="dev_T2", assignee_json={"role": "dev"}),
        ])
    return run_id


def _nodes(run_id: str, specs: list[dict]) -> None:
    with session_scope() as s:
        s.query(Node).filter(Node.run_id == run_id).delete()
        for index, spec in enumerate(specs):
            s.add(Node(
                run_id=run_id, node_key=spec["key"], type=spec.get("type", "AGENT"),
                name=spec.get("name", spec["key"]), phase=spec.get("phase", "execution"),
                status=spec.get("status", "pending"), deps_json=spec.get("deps", []),
                wave=spec.get("wave", 1), max_attempts=spec.get("max_attempts", 1),
                config_json=spec.get("config", {}), order_index=index,
            ))


def _node(run_id: str, key: str) -> Node:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()


def _status(run_id: str) -> dict[str, str]:
    with session_scope() as s:
        rows = s.query(Node).filter(Node.run_id == run_id).all()
        return {row.node_key: row.status for row in rows}


def _task_status(run_id: str) -> dict[str, str]:
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
        return {row.task_uid: row.status for row in rows}


def _events(run_id: str, kind: str) -> list[dict]:
    return [e for e in load_events(run_id) if e["type"] == kind]


def test_human_role_opens_gate_even_without_human_gate_type(monkeypatch) -> None:
    """human=true 的角色挂在普通类型上，也必须等人；执行器一次都不能被调用。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "sign_off", "type": "AGENT", "wave": 1,
         "config": {"role_key": "human_gate", "type_key": "judge.qa"}},
    ])

    async def boom(ctx):  # pragma: no cover - 被调用即失败
        raise AssertionError(f"人工角色不该进执行器：{ctx.node_key}")

    monkeypatch.setattr(orch_mod, "execute_node", boom)
    asyncio.run(Orchestrator()._loop(run_id))

    assert _status(run_id)["sign_off"] == "waiting_human"
    with session_scope() as s:
        gate = s.query(Gate).filter(Gate.run_id == run_id, Gate.status == "open").one()
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "sign_off").one()
        assert gate.node_id == node.id
        assert s.get(Run, run_id).status == "waiting_human"


def test_human_proxy_role_is_also_gated(monkeypatch) -> None:
    """human_proxy 同样是 manual 角色：声明优先于 type。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "proxy", "type": "PASS", "wave": 1, "config": {"role_key": "human-proxy"}},
    ])

    async def boom(ctx):  # pragma: no cover
        raise AssertionError("human_proxy 不该自动跑")

    monkeypatch.setattr(orch_mod, "execute_node", boom)
    asyncio.run(Orchestrator()._loop(run_id))
    assert _status(run_id)["proxy"] == "waiting_human"


def test_block_verdict_resets_target_node_and_downstream(monkeypatch) -> None:
    """角色返回 block：目标节点与下游回 pending，判据节点轮次 +1，第二轮通过后收敛。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "dev_T1", "wave": 1, "config": {"task_uid": "T1"}},
        {"key": "dev_T2", "wave": 2, "deps": ["dev_T1"], "config": {"task_uid": "T2"}},
        {"key": "verify", "type": "VERIFY", "wave": 3, "deps": ["dev_T1", "dev_T2"]},
        {"key": "senior", "type": "AGENT", "wave": 4, "deps": ["verify"],
         "config": {"role_key": "senior_qa", "type_key": "judge.qa",
                    "round": 1, "max_rounds": 3}},
    ])
    calls = {"senior": 0, "dev_T2": 0}

    async def fake_execute(ctx):
        if ctx.node_key == "senior":
            calls["senior"] += 1
            if calls["senior"] == 1:
                return {"role": "senior_qa", "verdict": "block", "summary": "T2 缺少用例",
                        "targets": ["T2"], "blocking": 1}
            return {"role": "senior_qa", "verdict": "pass", "summary": "通过", "targets": []}
        if ctx.node_key == "dev_T2":
            calls["dev_T2"] += 1
        return {"summary": "ok"}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute)
    asyncio.run(Orchestrator()._loop(run_id))

    senior = _node(run_id, "senior")
    assert senior.status == "done"
    assert senior.config_json["round"] == 2
    assert _status(run_id)["dev_T2"] == "done"
    assert _status(run_id)["verify"] == "done"
    blocked = _events(run_id, "role_blocked")
    assert len(blocked) == 1
    assert blocked[0]["payload"]["targets"] == ["dev_T2"]
    assert blocked[0]["payload"]["escalated"] is False
    # 任务状态由真实 dev 执行器（runners._run_dev）落 done；这里用桩，只验"重跑了一次"。
    assert calls["dev_T2"] == 2


def test_block_without_targets_escalates_instead_of_rerunning_everything(monkeypatch) -> None:
    """定位不到返工目标时不许全量重跑：直接开人工门。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "dev_T1", "wave": 1, "config": {"task_uid": "T1"}},
        {"key": "critic", "type": "AGENT", "wave": 2, "deps": ["dev_T1"],
         "config": {"role_key": "critic", "round": 1, "max_rounds": 3}},
    ])

    async def fake_execute(ctx):
        if ctx.node_key == "critic":
            return {"verdict": "block", "summary": "说不清哪里不对", "targets": []}
        return {"summary": "ok"}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute)
    asyncio.run(Orchestrator()._loop(run_id))

    assert _node(run_id, "critic").status == "waiting_human"
    with session_scope() as s:
        assert s.query(Gate).filter(Gate.run_id == run_id, Gate.status == "open").count() == 1
    blocked = _events(run_id, "role_blocked")
    assert blocked and blocked[-1]["payload"]["escalated"] is True


def test_restore_to_invalidates_downstream_and_keeps_restore_node_done(monkeypatch) -> None:
    """回滚节点返回 restore_to：目标与下游回 pending，回滚节点自身仍是 done 且计数落库。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "dev_T1", "wave": 1, "status": "done", "config": {"task_uid": "T1"}},
        {"key": "dev_T2", "wave": 2, "status": "done", "deps": ["dev_T1"],
         "config": {"task_uid": "T2"}},
        {"key": "rollback", "type": "AGENT", "wave": 3, "deps": ["dev_T2"],
         "status": "pending", "config": {"role_key": "restore", "max_restores": 3}},
        {"key": "tail", "type": "PASS", "wave": 4, "deps": ["dev_T2"], "status": "done"},
    ])
    calls = {"n": 0, "dev_T2": 0}

    async def fake_execute(ctx):
        if ctx.node_key == "rollback":
            calls["n"] += 1
            if calls["n"] == 1:
                return {"role": "restore", "verdict": "pass", "summary": "回滚到 T1",
                        "restore_to": "dev_T1"}
            return {"summary": "ok"}
        if ctx.node_key == "dev_T2":
            calls["dev_T2"] += 1
        return {"summary": "ok"}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute)
    asyncio.run(Orchestrator()._loop(run_id))

    rollback = _node(run_id, "rollback")
    # 回滚节点自己不能因为被自己作废而重跑（否则会反复回滚）。
    assert calls["n"] == 1
    assert rollback.status == "done"
    assert rollback.config_json["restore_count"] == 1
    restored = _events(run_id, "nodes_restored")
    assert len(restored) == 1
    assert restored[0]["payload"]["restore_to"] == "dev_T1"
    # 锚点按 order_index 作废：dev_T1 之后的所有已结算节点都算下游；
    # 回滚节点自己不在名单里（它会被立刻改回 done，不对外呈现自回滚）。
    assert set(restored[0]["payload"]["invalidated"]) == {"dev_T1", "dev_T2", "tail"}
    assert _status(run_id)["dev_T2"] == "done"  # 重跑后回到 done
    assert calls["dev_T2"] == 1  # 被作废后确实重跑了一次（桩不写任务状态）


def test_restore_limit_fails_run(monkeypatch) -> None:
    """回滚到上限仍被要求回滚：保留 last good 不再回滚，run 直接 failed。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "dev_T1", "wave": 1, "status": "done", "config": {"task_uid": "T1"}},
        {"key": "rollback", "type": "AGENT", "wave": 2, "deps": ["dev_T1"],
         "config": {"role_key": "restore", "max_restores": 2, "restore_count": 2}},
    ])

    async def fake_execute(ctx):
        if ctx.node_key == "rollback":
            return {"verdict": "pass", "summary": "还想再回滚一次", "restore_to": "dev_T1"}
        return {"summary": "ok"}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute)
    asyncio.run(Orchestrator()._loop(run_id))

    rollback = _node(run_id, "rollback")
    assert rollback.status == "failed"
    assert rollback.config_json["restore_count"] == 2  # 不增次数，保留 last good
    with session_scope() as s:
        assert s.get(Run, run_id).status == "failed"
        assert s.query(Gate).filter(Gate.run_id == run_id, Gate.status == "open").count() == 0
    assert _events(run_id, "nodes_restored") == []
    assert _events(run_id, "run_error")


def test_restore_target_missing_only_warns(monkeypatch) -> None:
    """回滚目标不在本次运行里：不留痕式失败，只 warn，节点仍算完成。"""
    run_id = _new_run()
    _nodes(run_id, [
        {"key": "rollback", "type": "AGENT", "wave": 1,
         "config": {"role_key": "restore"}},
    ])

    async def fake_execute(ctx):
        return {"verdict": "pass", "summary": "回滚到不存在的节点", "restore_to": "nope"}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute)
    asyncio.run(Orchestrator()._loop(run_id))

    assert _status(run_id)["rollback"] == "done"
    logs = [e for e in _events(run_id, "node_log") if "不在本次运行" in e["payload"].get("message", "")]
    assert logs, "缺少未命中目标的告警"
