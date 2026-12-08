"""``LangGraphHarness(checkpoint_path=...)`` 的用例：检查点真的落 SQLite、跨实例可复用。

只碰契约与 harness，不碰 FastAPI/DB；CI 的 harness job 装了
``langgraph-checkpoint-sqlite`` 才会跑，否则整文件 skip。
"""

from __future__ import annotations

import asyncio
import importlib
import sqlite3
from pathlib import Path

import pytest

from am_contracts import (
    GateDecision,
    HarnessError,
    NodeInvocation,
    NodeResult,
    NodeStatus,
)
from am_harness import LangGraphHarness
from am_harness.pending_store import PendingStore

pytest.importorskip("langgraph", reason="可选依赖 langgraph 未安装")
pytest.importorskip("langgraph.checkpoint.sqlite.aio", reason="未装 langgraph-checkpoint-sqlite")


def _call(
    *,
    run_id: str = "r1",
    node_key: str = "dev_T1",
    type_key: str = "agent.dev",
    extra: dict[str, object] | None = None,
) -> NodeInvocation:
    return NodeInvocation(
        run_id=run_id,
        node_id=7,
        node_key=node_key,
        type=type_key,
        type_key=type_key,
        name="开发 T1",
        phase="develop",
        attempt_no=1,
        extra=extra or {},
    )


def _done(summary: str = "ok") -> NodeResult:
    return NodeResult(status=NodeStatus.DONE, summary=summary)


def _count_checkpoints(db: Path) -> int:
    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT count(*) FROM checkpoints").fetchone()
    return int(row[0])


def test_checkpoint_file_is_written(tmp_path: Path) -> None:
    db = tmp_path / "checkpoints.sqlite"

    async def impl(call: NodeInvocation) -> NodeResult:
        return _done()

    harness = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    result = asyncio.run(harness.execute(_call()))

    assert result.status is NodeStatus.DONE
    assert db.is_file() and db.stat().st_size > 0
    assert _count_checkpoints(db) >= 1


def test_another_instance_reads_the_persisted_thread(tmp_path: Path) -> None:
    """检查点真落库：换一个 saver 实例，仍能读到同一 thread_id 的快照。

    注意 ``invoke`` 带了输入，LangGraph 会从 START 重新走一遍（与 MemorySaver
    行为一致），所以这里不假设「已完成线程不再执行」。
    """
    db = tmp_path / "checkpoints.sqlite"

    async def impl(call: NodeInvocation) -> NodeResult:
        return _done("落库的摘要")

    harness = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    assert asyncio.run(harness.execute(_call())).status is NodeStatus.DONE

    async def read_back() -> object:
        mod = importlib.import_module("langgraph.checkpoint.sqlite.aio")
        async with mod.AsyncSqliteSaver.from_conn_string(str(db)) as saver:
            return await saver.aget_tuple({"configurable": {"thread_id": "r1:dev_T1:1"}})

    snapshot = asyncio.run(read_back())
    assert snapshot is not None
    assert snapshot.metadata["step"] >= 1
    # channel_values 的键随状态模式变化（实测是 __root__），用 repr 找摘要即可。
    # 注意 NodeResult 是自定义类型，langgraph 目前会给「未注册 msgpack 类型」告警。
    assert "落库的摘要" in repr(snapshot.checkpoint["channel_values"])


def test_gate_suspends_then_resume_with_sqlite(tmp_path: Path) -> None:
    db = tmp_path / "checkpoints.sqlite"
    calls: list[str] = []

    async def impl(call: NodeInvocation) -> NodeResult:
        calls.append(call.node_key)
        return _done("已按裁决放行")

    harness = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    suspended = asyncio.run(harness.execute(_call(node_key="gate_accept", type_key="human.gate")))

    assert suspended.status is NodeStatus.WAITING_HUMAN
    assert calls == []  # interrupt 之前不许有副作用
    assert _count_checkpoints(db) >= 1

    asyncio.run(harness.resume("r1", GateDecision(gate_id=11, action="approve")))

    assert calls == ["gate_accept"]
    report = asyncio.run(harness.recover("r1"))
    assert report.gates_pending == 0
    assert any("SQLite" in note for note in report.notes)


def test_recover_notes_differ_between_memory_and_sqlite(tmp_path: Path) -> None:
    async def impl(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 不执行节点
        return _done()

    memory = LangGraphHarness(node_impl=impl)
    sqlite_harness = LangGraphHarness(
        node_impl=impl, checkpoint_path=str(tmp_path / "checkpoints.sqlite")
    )

    memory_notes = asyncio.run(memory.recover()).notes
    sqlite_notes = asyncio.run(sqlite_harness.recover()).notes

    assert any("MemorySaver" in note for note in memory_notes)
    assert any("SQLite" in note for note in sqlite_notes)


def test_fresh_instance_resumes_from_persisted_gate(tmp_path: Path) -> None:
    """进程 A 挂起写盘；进程 B（新 harness + 新 store）按 payload 里的 gate_id 续跑。"""
    db = tmp_path / "checkpoints.sqlite"
    calls: list[str] = []

    async def impl_a(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 门不执行
        raise AssertionError("挂起时不该执行节点")

    async def impl_b(call: NodeInvocation) -> NodeResult:
        calls.append(call.node_key)
        return _done("跨实例放行")

    first = LangGraphHarness(node_impl=impl_a, checkpoint_path=str(db))
    suspended = asyncio.run(
        first.execute(_call(node_key="gate_accept", type_key="human.gate", extra={"gate_id": 21}))
    )
    assert suspended.status is NodeStatus.WAITING_HUMAN
    assert calls == []

    second_store = PendingStore(str(db))
    row = second_store.load(21)
    assert row is not None
    assert row.thread_id == "r1:gate_accept:1"
    assert '"gate_id": 21' in row.payload_json

    second = LangGraphHarness(
        node_impl=impl_b, checkpoint_path=str(db), pending_store=second_store
    )
    assert asyncio.run(second.recover("r1")).gates_pending == 1

    asyncio.run(second.resume("r1", GateDecision(gate_id=21, action="approve")))

    assert calls == ["gate_accept"]
    assert asyncio.run(second.recover("r1")).gates_pending == 0
    assert second_store.load(21) is None


def test_fresh_instance_resumes_by_unique_gate_fallback(tmp_path: Path) -> None:
    """没带 gate_id 时落的是稳定键；后端仍传 DB 整型 id，该 run 只有一个门就兜底命中。"""
    db = tmp_path / "checkpoints.sqlite"
    calls: list[str] = []

    async def impl(call: NodeInvocation) -> NodeResult:
        calls.append(call.node_key)
        return _done("按唯一待决门放行")

    first = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    asyncio.run(first.execute(_call(node_key="gate_accept", type_key="human.gate")))

    second = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    asyncio.run(second.resume("r1", GateDecision(gate_id=11, action="approve")))

    assert calls == ["gate_accept"]
    assert asyncio.run(second.recover("r1")).gates_pending == 0


def test_resume_unknown_gate_with_pending_store_raises(tmp_path: Path) -> None:
    async def impl(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 不执行节点
        return _done()

    harness = LangGraphHarness(
        node_impl=impl, checkpoint_path=str(tmp_path / "checkpoints.sqlite")
    )
    with pytest.raises(HarnessError, match="没有等待裁决"):
        asyncio.run(harness.resume("r1", GateDecision(gate_id=99, action="approve")))
