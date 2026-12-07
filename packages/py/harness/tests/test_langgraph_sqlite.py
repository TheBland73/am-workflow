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
    assert any("进程内" in note for note in report.notes)


def test_recover_notes_point_to_single_store() -> None:
    """两种 saver 的说明都指向同一件事：只剩进程内一份，跨进程要重新设计。"""
    async def impl(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 不执行节点
        return _done()

    memory = LangGraphHarness(node_impl=impl)

    notes = asyncio.run(memory.recover()).notes

    assert any("进程内" in note for note in notes)
    assert any("单一存储" in note for note in notes)


def test_fresh_instance_cannot_resume_from_disk(tmp_path: Path) -> None:
    """P1-4 起待决门索引只在进程内：换实例按 gate_id 续跑要报错，而不是假装接上。

    意图变了：删掉 ``pending_store`` 之后，「跨进程续跑」不再是这个类的承诺——
    检查点仍落盘，但「哪个门在等谁」不再有第二份 SQLite 副本可查。
    """
    db = tmp_path / "checkpoints.sqlite"

    async def impl(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 门不执行
        raise AssertionError("挂起时不该执行节点")

    first = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    suspended = asyncio.run(first.execute(_call(node_key="gate_accept", type_key="human.gate")))
    assert suspended.status is NodeStatus.WAITING_HUMAN

    second = LangGraphHarness(node_impl=impl, checkpoint_path=str(db))
    with pytest.raises(HarnessError, match="只在进程内"):
        asyncio.run(second.resume("r1", GateDecision(gate_id=11, action="approve")))


def test_resume_unknown_gate_raises(tmp_path: Path) -> None:
    async def impl(call: NodeInvocation) -> NodeResult:  # pragma: no cover - 不执行节点
        return _done()

    harness = LangGraphHarness(
        node_impl=impl, checkpoint_path=str(tmp_path / "checkpoints.sqlite")
    )
    with pytest.raises(HarnessError, match="没有等待裁决"):
        asyncio.run(harness.resume("r1", GateDecision(gate_id=99, action="approve")))
