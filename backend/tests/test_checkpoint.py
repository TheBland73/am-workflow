"""节点 checkpoint（P0-5）行为测试：工作区摘要、attempt 落库、重启后复用。

全部在临时工作区上跑：工作区路径来自 ``workspace_dir(run_id)``，而测试环境的
``AM_RUNS_DIR`` 由 ``conftest.py`` 指到临时目录，因此不会碰真实仓库。
"""

from __future__ import annotations

import asyncio

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Node, NodeAttempt, Run, Workflow, new_run_id, utcnow
from app.engine import checkpoint
from app.engine.events import load_events
from app.engine.runners.base import NodeContext, NodeFailureError
from app.engine.templates import seed_defaults
from app.storage import workspace_dir


def _make_node(
    *,
    files: dict[str, str] | None = None,
    task_uid: str | None = "T1",
    node_status: str = "pending",
    run_status: str = "running",
) -> tuple[str, NodeContext]:
    """建一条运行 + 一个 dev 节点 + 一次 running attempt，并铺好工作区文件。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=workflow_id, status=run_status, config_json={}))
        s.flush()
        config = {"task_uid": task_uid} if task_uid else {}
        node = Node(
            run_id=run_id, node_key="dev_T1", type="AGENT", name="实现任务", phase="dev",
            status=node_status, order_index=1, max_attempts=3, config_json=config,
        )
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        node_id, attempt_id = node.id, attempt.id

    for name, body in (files or {"src/app.py": "VALUE = 1\n"}).items():
        target = workspace_dir(run_id) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")

    ctx = NodeContext(
        run_id=run_id, node_id=node_id, node_key="dev_T1", type="AGENT", name="实现任务",
        phase="dev", config=config, assignee={}, attempt_id=attempt_id, attempt_no=1,
    )
    return run_id, ctx


def _attempt_snapshot(attempt_id: int) -> dict:
    """读 attempt 的落库状态（status + checkpoint_json），供断言使用。"""
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        assert row is not None, f"attempt 不存在：{attempt_id}"
        return {"status": row.status, "checkpoint": dict(row.checkpoint_json or {})}


def _close_attempt(attempt_id: int, status: str = "done") -> None:
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        row.status = status
        row.finished_at = utcnow()


def _node_status(node_id: int) -> str:
    with session_scope() as s:
        return s.get(Node, node_id).status


def test_digest_workspace_tracks_content_and_listing(tmp_path) -> None:
    """摘要对内容与清单都敏感，且跳过缓存目录。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("A = 1\n", encoding="utf-8")
    baseline = checkpoint.digest_workspace(ws)
    assert checkpoint.digest_workspace(ws) == baseline

    (ws / "a.py").write_text("A = 2\n", encoding="utf-8")
    changed = checkpoint.digest_workspace(ws)
    assert changed != baseline

    (ws / "b.py").write_text("B = 3\n", encoding="utf-8")
    with_b = checkpoint.digest_workspace(ws)
    assert with_b not in (baseline, changed)

    (ws / "b.py").unlink()
    assert checkpoint.digest_workspace(ws) == changed

    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "a.cpython-313.pyc").write_bytes(b"\x00\x01")
    assert checkpoint.digest_workspace(ws) == changed


def test_begin_and_finish_write_checkpoint() -> None:
    """begin 记开始摘要，finish 补结束摘要与 changed=False（工作区没动）。"""
    _run_id, ctx = _make_node()

    started = checkpoint.begin(ctx)

    assert started["attempt_no"] == 1
    assert started["node_key"] == "dev_T1"
    assert len(started["workspace_digest"]) == 64
    assert (
        _attempt_snapshot(ctx.attempt_id)["checkpoint"]["workspace_digest"]
        == started["workspace_digest"]
    )

    state = checkpoint.finish(ctx)

    assert state["changed"] is False
    assert state["end_digest"] == state["workspace_digest"] == started["workspace_digest"]
    stored = _attempt_snapshot(ctx.attempt_id)["checkpoint"]
    assert stored["workspace_digest"] == started["workspace_digest"]
    assert stored["end_digest"] == state["end_digest"]
    assert stored["changed"] is False
    assert stored["node_key"] == "dev_T1"
    assert stored["attempt_no"] == 1


def test_finish_marks_changed_when_node_writes() -> None:
    """节点真的写了文件 → end_digest 变化、changed=True，并落在 attempt 上。"""
    run_id, ctx = _make_node()
    checkpoint.begin(ctx)

    (workspace_dir(run_id) / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    (workspace_dir(run_id) / "src" / "extra.py").write_text("EXTRA = 1\n", encoding="utf-8")
    state = checkpoint.finish(ctx)

    assert state["changed"] is True
    assert state["end_digest"] != state["workspace_digest"]
    assert _attempt_snapshot(ctx.attempt_id)["checkpoint"]["changed"] is True


def test_finish_requires_begin() -> None:
    """没 begin 就 finish：判不出变没变，硬失败而不是写个假结论。"""
    _run_id, ctx = _make_node()

    with pytest.raises(NodeFailureError) as excinfo:
        checkpoint.finish(ctx)

    assert "没有起始摘要" in str(excinfo.value)


def test_begin_requires_attempt() -> None:
    """没有 attempt 记录（attempt_id<=0）时不能读写 checkpoint。"""
    _run_id, ctx = _make_node()
    ctx.attempt_id = 0

    with pytest.raises(NodeFailureError):
        checkpoint.begin(ctx)


def test_can_reuse_true_when_workspace_unchanged() -> None:
    """工作区自上次成功结束后没变 → 可复用。"""
    _run_id, ctx = _make_node()
    checkpoint.begin(ctx)
    checkpoint.finish(ctx)
    _close_attempt(ctx.attempt_id, "done")

    assert checkpoint.can_reuse(ctx) is True
    data = checkpoint.reusable_checkpoint(ctx)
    assert data is not None
    assert data["node_key"] == "dev_T1"


def test_can_reuse_false_after_workspace_change() -> None:
    """改一个工作区文件 → 摘要不符，不能复用。"""
    run_id, ctx = _make_node()
    checkpoint.begin(ctx)
    checkpoint.finish(ctx)
    _close_attempt(ctx.attempt_id, "done")
    assert checkpoint.can_reuse(ctx) is True

    (workspace_dir(run_id) / "src" / "app.py").write_text("VALUE = 99\n", encoding="utf-8")

    assert checkpoint.can_reuse(ctx) is False


def test_can_reuse_false_without_successful_attempt() -> None:
    """上次 attempt 失败/未回执 → 没有成功结论，不能复用。"""
    _run_id, ctx = _make_node()
    checkpoint.begin(ctx)
    checkpoint.finish(ctx)
    _close_attempt(ctx.attempt_id, "failed")

    assert checkpoint.can_reuse(ctx) is False


def test_recover_reuses_unchanged_node(monkeypatch) -> None:
    """重启恢复命中复用：节点标回 done、发 node_reused、不重跑节点。"""
    from app.engine.orchestrator import Orchestrator, orchestrator

    started: list[str] = []

    def fake_start(run_id: str) -> None:
        started.append(run_id)

    monkeypatch.setattr(orchestrator, "start", fake_start)

    run_id, ctx = _make_node(task_uid=None)
    checkpoint.begin(ctx)
    (workspace_dir(run_id) / "src" / "app.py").write_text("VALUE = 7\n", encoding="utf-8")
    assert checkpoint.finish(ctx)["changed"] is True
    _close_attempt(ctx.attempt_id, "done")

    asyncio.run(Orchestrator.recover(orchestrator))

    assert _node_status(ctx.node_id) == "done"
    reused = [e for e in load_events(run_id) if e["type"] == "node_reused"]
    assert len(reused) == 1
    assert reused[0]["node_id"] == ctx.node_id
    assert reused[0]["payload"]["node_key"] == "dev_T1"
    assert reused[0]["payload"]["summary"] == "工作区未变，复用上次结果"
    assert run_id in started


def test_recover_does_not_reuse_changed_node(monkeypatch) -> None:
    """工作区变了：恢复只重置状态，不把节点标成 done。"""
    from app.engine.orchestrator import Orchestrator, orchestrator

    def fake_start(run_id: str) -> None:
        return None

    monkeypatch.setattr(orchestrator, "start", fake_start)

    run_id, ctx = _make_node(task_uid=None)
    checkpoint.begin(ctx)
    checkpoint.finish(ctx)
    _close_attempt(ctx.attempt_id, "done")
    (workspace_dir(run_id) / "src" / "app.py").write_text("VALUE = 42\n", encoding="utf-8")

    asyncio.run(Orchestrator.recover(orchestrator))

    assert _node_status(ctx.node_id) == "pending"
    assert not [e for e in load_events(run_id) if e["type"] == "node_reused"]
