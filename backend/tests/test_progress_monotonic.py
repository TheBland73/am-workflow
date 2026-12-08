"""推进单向：执行权易主之后，旧执行者不能再改写节点状态，调度器也不能把「还在跑」判成死锁。

真机上一条运行被杀掉的过程：旧进程没退干净，新进程启动时调用 recover()，把旧进程正在跑的
attempt 判死、节点打回 pending，然后自己也调度同一批节点；旧进程收尾时又把已经判死的 attempt
覆盖成 done、把节点写回 pending。加上「有节点在跑就判停滞」这条，运行在另一个节点正常工作时
整条失败。这里把三个动作各自的单向性钉死。
"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, Run, Workflow
from app.engine.events import load_events
from app.engine.orchestrator import Orchestrator, orchestrator
from app.engine.orchestrator.base import _now
from app.engine.templates import seed_defaults
from app.engine.usage import BudgetExceededError

_counter = iter(range(1, 1000))


def _graph(*, self_status: str = "running", target_status: str = "done",
           round_no: int = 1) -> tuple[str, dict[str, int]]:
    """最小运行：target ← self。self 是发起返工/回流的那一步。"""
    init_db()
    seed_defaults()
    run_id = f"monotonic-run-{next(_counter)}"
    ids: dict[str, int] = {}
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running", config_json={}, idea_text=""))
        s.flush()
        specs = {
            "target": dict(node_key="target", name="讨论会议", type="MEETING", status=target_status,
                           deps_json=[], order_index=0),
            "self": dict(node_key="self", name="评审会议", type="MEETING", status=self_status,
                         deps_json=["target"], order_index=1, wave=1,
                         config_json={"round": round_no, "max_rounds": 3}),
        }
        for spec in specs.values():
            node = Node(run_id=run_id, **spec)
            s.add(node)
            s.flush()
            ids[spec["node_key"]] = node.id
    return run_id, ids


def _node(orch: Orchestrator, run_id: str, key: str) -> dict:
    _, nodes = orch._load(run_id)
    return next(n for n in nodes if n["node_key"] == key)


def _attempt(node_id: int, *, heartbeat: timedelta | None = None,
             status: str = "running") -> int:
    with session_scope() as s:
        row = NodeAttempt(node_id=node_id, attempt_no=7, status=status,
                          heartbeat_at=None if heartbeat is None else _now() - heartbeat)
        s.add(row)
        s.flush()
        return row.id


def _attempt_status(attempt_id: int) -> tuple[str, str | None]:
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        return row.status, row.error


def _node_status(run_id: str, key: str) -> str:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one().status


def test_a_superseded_executor_cannot_write_node_state(monkeypatch) -> None:
    """attempt 在执行途中被判死：这次执行的结果不入账，节点保持别人写下的 done。"""
    run_id, ids = _graph(self_status="running")
    orch = Orchestrator()
    seen: dict[str, int] = {}

    async def fake_execute(ctx):
        seen["attempt"] = ctx.attempt_id
        # 另一个执行者接手：判死本次 attempt，并把节点写成 done。
        with session_scope() as s:
            row = s.get(NodeAttempt, ctx.attempt_id)
            row.status, row.error, row.finished_at = "failed", "进程重启，未回执的 attempt 作废", _now()
            s.get(Node, ids["self"]).status = "done"
        return {}

    monkeypatch.setattr("app.engine.orchestrator.execute_node", fake_execute)
    asyncio.run(orch._run_attempt(run_id, _node(orch, run_id, "self")))

    assert _node_status(run_id, "self") == "done"            # 没有被僵尸执行器改回 pending/done 之外的任何状态
    assert _attempt_status(seen["attempt"]) == ("failed", "进程重启，未回执的 attempt 作废")
    warnings = [e["payload"]["message"] for e in load_events(run_id)
                if e["type"] == "node_log" and e["payload"].get("level") == "warn"]
    assert any("收据已被作废" in message for message in warnings)


def test_a_failing_superseded_executor_does_not_consume_attempts(monkeypatch) -> None:
    """僵尸执行器抛错也不入账：不吃重试次数、不写 feedback、不动节点状态。"""
    run_id, ids = _graph(self_status="running")
    orch = Orchestrator()

    async def fake_execute(ctx):
        with session_scope() as s:
            row = s.get(NodeAttempt, ctx.attempt_id)
            row.status, row.finished_at = "failed", _now()
            s.get(Node, ids["self"]).status = "pending"
        raise RuntimeError("模型超时")

    monkeypatch.setattr("app.engine.orchestrator.execute_node", fake_execute)
    asyncio.run(orch._run_attempt(run_id, _node(orch, run_id, "self")))

    with session_scope() as s:
        node = s.get(Node, ids["self"])
        assert node.status == "pending"
        assert "feedback" not in (node.config_json or {})
        assert "retry_count" not in (node.config_json or {})


def test_recover_leaves_a_live_executor_alone(monkeypatch, started) -> None:
    """心跳新鲜的执行记录：恢复流程既不判死也不抢调度权，等它的心跳过期再说。"""
    run_id, ids = _graph(self_status="running")
    attempt_id = _attempt(ids["self"], heartbeat=timedelta(seconds=1))
    monkeypatch.setattr(orchestrator, "_recover_later", _noop)
    orchestrator._recheck = None

    asyncio.run(Orchestrator.recover(orchestrator))

    assert _attempt_status(attempt_id)[0] == "running"
    assert _node_status(run_id, "self") == "running"
    assert run_id not in started
    assert orchestrator._deferred is True
    assert [e for e in load_events(run_id) if e["type"] == "run_recovered"] == []


def test_recover_takes_over_once_the_heartbeat_is_stale(started) -> None:
    """心跳过期：与从前一样作废 attempt、节点回待调度并重新拉起。"""
    run_id, ids = _graph(self_status="running")
    attempt_id = _attempt(ids["self"], heartbeat=timedelta(seconds=settings.attempt_stale_s + 30))

    asyncio.run(Orchestrator.recover(orchestrator))

    assert _attempt_status(attempt_id)[0] == "failed"
    assert _node_status(run_id, "self") == "pending"
    assert run_id in started


def test_the_loop_does_not_declare_a_stall_while_a_node_is_running() -> None:
    """有节点带着新鲜心跳还在跑：没有就绪节点是正常的，不能判成调度停滞。"""
    run_id, ids = _graph(self_status="running")
    _attempt(ids["self"], heartbeat=timedelta(seconds=1))

    async def run_then_stop() -> str:
        orch = Orchestrator()
        task = asyncio.create_task(orch._loop(run_id))
        # 超过「连撞 5 轮」的窗口：没有活性判断时这里已经把运行判死了。
        await asyncio.sleep(6.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with session_scope() as s:
            return s.get(Run, run_id).status

    assert asyncio.run(run_then_stop()) == "running"


def test_a_budget_exhausted_node_fails_the_run_without_a_gate(monkeypatch) -> None:
    """预算耗尽直接终结运行：不开可以反复点「同意」的升级门。

    真机上 discuss 就是这样烧掉 79 次尝试的：每次失败原因里的剩余额度不同，
    `_escalation_repeated` 的文本比对永远不命中，于是「失败 → 门 → 批准重跑 → 再失败」
    一直转到预算变成负数。
    """
    run_id, ids = _graph(self_status="running")
    orch = Orchestrator()

    async def fake_execute(_ctx):
        raise BudgetExceededError("运行 token 预算已耗尽（剩余 -866581）")

    monkeypatch.setattr("app.engine.orchestrator.execute_node", fake_execute)
    asyncio.run(orch._run_attempt(run_id, _node(orch, run_id, "self")))

    with session_scope() as s:
        assert s.get(Run, run_id).status == "failed"
        node = s.get(Node, ids["self"])
        assert node.status == "failed"
        assert (node.config_json or {}).get("budget_exhausted") is True
        assert s.query(Gate).filter(Gate.run_id == run_id).count() == 0   # 没有开门
        last = (s.query(NodeAttempt).filter(NodeAttempt.node_id == ids["self"])
                .order_by(NodeAttempt.id.desc()).first())
        assert last is not None and last.status == "failed"
    events = load_events(run_id)
    kinds = [e["type"] for e in events]
    assert kinds[-3:] == ["node_failed", "node_log", "run_error"]
    assert "gate_requested" not in kinds
    assert "预算已耗尽" in events[-1]["payload"]["error"]


def test_a_replayed_reroute_does_not_burn_a_round(monkeypatch) -> None:
    """同一份回流被重放：目标正在跑，这次不重复计轮、只把发起节点放回可调度。"""
    run_id, _ids = _graph(self_status="running", target_status="running", round_no=1)
    orch = Orchestrator()

    asyncio.run(orch._handle_reroute(
        run_id, _node(orch, run_id, "self"),
        {"targets": ["target"], "feedback": "D3 需要复议", "self_feedback": ""}))

    self_node = _node(orch, run_id, "self")
    assert self_node["status"] == "pending"
    assert self_node["config"]["round"] == 1                        # 轮次没有被空耗
    assert "feedback" not in self_node["config"]
    assert _node_status(run_id, "target") == "running"              # 目标在跑，不动它
    events = load_events(run_id)
    assert [e["type"] for e in events] == ["node_rerouted", "node_log"]
    assert events[0]["payload"]["targets"] == []
    assert events[0]["payload"]["duplicate"] is True
    assert "不重复计入轮次" in events[1]["payload"]["message"]


async def _noop() -> None:
    return None


@pytest.fixture
def started(monkeypatch) -> list[str]:
    """记录恢复流程重新拉起了哪些运行；不真的调度。"""
    calls: list[str] = []
    monkeypatch.setattr(orchestrator, "start", calls.append)
    return calls
