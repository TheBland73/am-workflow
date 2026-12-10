"""``AM_WORKSPACE_ROLLBACK`` 端到端：真跑检查点节点 → 开门 → 走 HTTP 驳回 → 工作区回退。

现有 ``test_workspace_rollback.py`` 直接调引擎函数验回滚算法，``e2e_demo.py`` 的
sdlc_v1 图里既没有 CHECKPOINT 节点也没有可回退的检查点，所以开关的 ``off`` / ``git``
行为此前没有一条端到端路径真正触发（见 2026-12-09/e2e-on-all-switches 的 notes）。

这里补上这一层：真实 run → 真实 ``orchestrator._run_node`` 执行 ``state.checkpoint``
角色（git 开关打开时落提交 + rescue ref）→ 真实确认点 → ``POST /api/gates/{id}/reject``
→ 断言工作区 HEAD 与内容回到检查点、代次 +1；开关关掉时同一路径只回状态、不碰磁盘。
"""
from __future__ import annotations

import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, Run, Workflow, new_run_id
from app.engine.node_types import seed_builtin_types
from app.engine.orchestrator import orchestrator
from app.engine.templates import seed_defaults
from app.main import app

GIT = shutil.which("git")

IDEA = "工作区回滚端到端：开关 AM_WORKSPACE_ROLLBACK 真回退检查点"
CHECKPOINT = "checkpoint"
GATE = "gate_checkpoint"


def _make_run() -> str:
    """最小图：一个 checkpoint 角色节点 + 一个以它为驳回目标的人工门。"""
    init_db()
    seed_defaults()
    seed_builtin_types()          # 与应用启动一致：state.checkpoint 类型要先入库
    with session_scope() as s:
        workflow = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  idea_text=IDEA)
        s.add(run)
        s.flush()
        run_id = run.id
        s.add_all([
            Node(run_id=run_id, node_key=CHECKPOINT, type="CHECKPOINT", name="检查点",
                 phase="execution", status="pending", deps_json=[], max_attempts=1,
                 config_json={"type_key": "state.checkpoint", "label": "checkpoint@1"},
                 order_index=0),
            Node(run_id=run_id, node_key=GATE, type="HUMAN_GATE", name="回退确认",
                 phase="execution", status="pending", deps_json=[CHECKPOINT],
                 max_attempts=0, config_json={"reject_target": CHECKPOINT},
                 order_index=1),
        ])
        s.flush()
    return run_id


def _run_node(run_id: str, node_key: str) -> None:
    """走真实编排器执行节点（检查点节点会真落工作区提交，人工门会真开门）。"""
    _, nodes = orchestrator._load(run_id)
    node = next(item for item in nodes if item["node_key"] == node_key)
    asyncio.run(orchestrator._run_node(run_id, node))


def _open_gate_id(run_id: str) -> int:
    with session_scope() as s:
        gate = (s.query(Gate).filter(Gate.run_id == run_id, Gate.status == "open")
                .order_by(Gate.id.desc()).first())
        assert gate is not None, "确认点没有开出来"
        return gate.id


def _epoch(run_id: str) -> int:
    with session_scope() as s:
        return int(s.get(Run, run_id).epoch or 0)


def _git_status(workspace) -> str:
    import subprocess

    proc = subprocess.run(
        ["git", "-C", str(workspace), "status", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


@pytest.mark.skipif(GIT is None, reason="需要 git 才能验证工作区回滚")
def test_checkpoint_then_reject_via_api_rewinds_workspace(monkeypatch) -> None:
    """git：HTTP 驳回后工作区回到检查点提交，未跟踪脏文件被清掉，代次 +1。"""
    monkeypatch.setattr(settings, "workspace_rollback", "git")
    # 裁决后会 kick 调度器；这里只验证一次回滚，别让整场运行把 pending 节点又跑起来。
    monkeypatch.setattr(orchestrator, "kick", lambda run_id: None)
    run_id = _make_run()
    workspace = storage.workspace_dir(run_id)
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "app.py").write_text("print('v1')\n", encoding="utf-8")

    _run_node(run_id, CHECKPOINT)
    head = storage.workspace_git_head(run_id)
    assert head, "打开开关后检查点节点没有落工作区提交"

    # 一轮 dev 写坏工作区：回滚后必须把内容和未跟踪产物都清回去。
    (workspace / "app.py").write_text("print('broken')\n", encoding="utf-8")
    (workspace / "junk.txt").write_text("untracked", encoding="utf-8")

    _run_node(run_id, GATE)
    gate_id = _open_gate_id(run_id)

    with TestClient(app) as client:
        response = client.post(
            f"/api/gates/{gate_id}/reject",
            json={"feedback": "回到检查点重做", "target_node": CHECKPOINT},
        )
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["status"] == "rejected"
    assert body["workspace"]["ok"] is True
    assert body["workspace"]["clean"] is True
    assert body["workspace"]["head"] == head
    assert storage.workspace_git_head(run_id) == head
    assert (workspace / "app.py").read_text(encoding="utf-8") == "print('v1')\n"
    assert not (workspace / "junk.txt").exists()
    assert _git_status(workspace) == ""
    assert body["epoch"] == 1
    assert _epoch(run_id) == 1
    with session_scope() as s:
        assert s.query(Node).filter(
            Node.run_id == run_id, Node.node_key == CHECKPOINT).one().status == "pending"


def test_reject_with_switch_off_only_restores_state(monkeypatch) -> None:
    """off（默认）：同一 HTTP 驳回路径只回状态，不建 git、不动磁盘。"""
    monkeypatch.setattr(settings, "workspace_rollback", "off")
    monkeypatch.setattr(orchestrator, "kick", lambda run_id: None)
    run_id = _make_run()
    workspace = storage.workspace_dir(run_id)
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "app.py").write_text("print('v1')\n", encoding="utf-8")

    _run_node(run_id, CHECKPOINT)
    assert not (workspace / ".git").exists(), "开关关掉时不应该初始化工作区仓库"
    (workspace / "app.py").write_text("print('broken')\n", encoding="utf-8")

    _run_node(run_id, GATE)
    gate_id = _open_gate_id(run_id)

    with TestClient(app) as client:
        response = client.post(
            f"/api/gates/{gate_id}/reject",
            json={"feedback": "退回状态", "target_node": CHECKPOINT},
        )
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["status"] == "rejected"
    assert "workspace" not in body
    assert _epoch(run_id) == 0
    # 磁盘保持原样：这正是开关关掉后的既有行为（回滚只回数据库状态）。
    assert (workspace / "app.py").read_text(encoding="utf-8") == "print('broken')\n"
    with session_scope() as s:
        assert s.query(Node).filter(
            Node.run_id == run_id, Node.node_key == CHECKPOINT).one().status == "pending"
