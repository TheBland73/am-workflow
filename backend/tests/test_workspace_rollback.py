"""工作区 git 化与运行代次（S14 · 02 C7）。

验收口径见 `docs/refactor/plans/02-运行规范控制.md` §⑤ 第 12–13 条：
- reject 后工作区 HEAD 回到 rescue sha 且 `git status` 干净；
- 运行代次 +1 后，旧决策的 target_hash 不再匹配（重放 409 stale_target）。
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from app import storage
from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine import gate_ledger
from app.engine.gates import decide_gate, request_gate
from app.engine.roles import support
from app.engine.templates import seed_defaults

GIT = shutil.which("git")

IDEA = "给小团队做一个反馈收集工具"


def _make_run() -> tuple[str, dict[str, int]]:
    """最小图（不依赖被其他用例改过的模板定义）。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text=IDEA)
        s.add(run)
        s.flush()
        run_id = run.id
        ids: dict[str, int] = {}
        for order, (key, node_type, deps) in enumerate((
            ("requirement", "AGENT", []),
            ("gate_design", "HUMAN_GATE", ["requirement"]),
            ("gate_proposal", "HUMAN_GATE", []),
        )):
            node = Node(run_id=run_id, node_key=key, type=node_type, name=key,
                        phase="execution", status="done", deps_json=deps,
                        max_attempts=3, config_json={}, order_index=order)
            s.add(node)
            s.flush()
            ids[key] = node.id
    return run_id, ids


def _git_status(workspace) -> str:
    proc = subprocess.run(
        ["git", "-C", str(workspace), "status", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


@pytest.mark.skipif(GIT is None, reason="需要 git 才能验证工作区回滚")
def test_reject_restores_workspace_head(monkeypatch) -> None:
    monkeypatch.setattr(settings, "workspace_rollback", "git")
    run_id, node_ids = _make_run()
    workspace = storage.workspace_dir(run_id)
    (workspace / "app.py").write_text("print('v1')\n", encoding="utf-8")

    head = storage.workspace_commit(run_id, epoch=0, message="epoch=0 baseline")
    assert head
    snapshot = support.snapshot_state(run_id, label="requirement@1")
    support.save_checkpoint(run_id, "requirement@1", snapshot, node_key="requirement")

    # 一轮 dev 把工作区写坏：回滚后必须回到 head，且未跟踪产物被清掉。
    (workspace / "app.py").write_text("print('broken')\n", encoding="utf-8")
    (workspace / "junk.txt").write_text("untracked", encoding="utf-8")

    gate = request_gate(run_id, node_ids["gate_design"])
    result = decide_gate(gate_id=gate["id"], action="reject", feedback="回滚到检查点",
                         target_node="requirement")

    assert result["status"] == "rejected"
    assert result["workspace"]["ok"] is True
    assert result["workspace"]["clean"] is True
    assert storage.workspace_git_head(run_id) == head
    assert (workspace / "app.py").read_text(encoding="utf-8") == "print('v1')\n"
    assert not (workspace / "junk.txt").exists()
    assert _git_status(workspace) == ""
    with session_scope() as s:
        assert int(s.get(Run, run_id).epoch or 0) == 1


def test_epoch_bump_invalidates_stale_decision(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gate_ledger", "on")
    run_id, node_ids = _make_run()
    gate = request_gate(run_id, node_ids["gate_proposal"])

    # 模拟回滚：代次 +1（回滚动作本身由 test_reject_restores_workspace_head 覆盖）。
    with session_scope() as s:
        assert gate_ledger.bump_run_epoch(s, run_id) == 1

    with pytest.raises(gate_ledger.GateConflictError) as caught:
        decide_gate(gate_id=gate["id"], action="approve", decided_by="tester",
                    idempotency_key="decided-before-rollback")
    assert caught.value.code == "stale_target"

    # 重新开门会按新代次登记哈希：同一个门在回滚后仍可正常裁决。
    reopened = request_gate(run_id, node_ids["gate_proposal"])
    assert reopened["epoch"] == 1
    result = decide_gate(gate_id=reopened["id"], action="approve", decided_by="tester")
    assert result["status"] == "approved"
