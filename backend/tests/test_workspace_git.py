"""工作区 git 化（P1-1）行为测试：全部在临时目录/tmp_path 里跑，不碰真实仓库。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Run, Workflow, new_run_id
from app.engine.runners.base import NodeFailureError
from app.engine.templates import seed_defaults
from app.engine.workspace_git import (
    branch_for_run,
    commit_node,
    ensure_repo,
    ensure_run_branch,
    export_bundle,
    record_run_git,
)
from app.storage import run_dir, workspace_dir

#: 与生产代码相同的提交身份，测试不读用户 git 配置。
_IDENTITY = ("-c", "user.name=am-workflow", "-c", "user.email=am@local")


def _git(cwd: Path, *args: str) -> str:
    """测试侧独立跑 git（不依赖被测模块的私有 ``_git``），语义与生产一致。"""
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = subprocess.run(
        ["git", *_IDENTITY, *args], cwd=str(cwd), env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} 失败：{proc.stderr}"
    return proc.stdout.strip()


def _workspace(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    for name, body in (files or {"main.py": "print('hello')\n"}).items():
        target = ws / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return ws


def _count(ws: Path) -> int:
    return int(_git(ws, "rev-list", "--count", "HEAD"))


def _head(ws: Path) -> str:
    return _git(ws, "rev-parse", "HEAD")


def test_ensure_repo_creates_initial_commit(tmp_path: Path) -> None:
    """临时工作区 ensure_repo 之后就是一个有首提交的 main 仓库。"""
    ws = _workspace(tmp_path)

    sha = ensure_repo(ws)

    assert (ws / ".git").is_dir()
    assert _git(ws, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert _head(ws) == sha
    assert _count(ws) == 1
    # 幂等：再次调用不重置分支、不造第二个首提交。
    assert ensure_repo(ws) == sha
    assert _count(ws) == 1


def test_commit_node_message_and_head(tmp_path: Path) -> None:
    """commit_node 产出 ``node:<key> attempt:<n>`` 提交，返回值就是新 head。"""
    ws = _workspace(tmp_path)
    ensure_repo(ws)
    (ws / "feature.py").write_text("VALUE = 2\n", encoding="utf-8")

    sha = commit_node(ws, node_key="dev_T1", attempt_no=2)

    assert sha == _head(ws)
    assert _git(ws, "log", "-1", "--pretty=%s") == "node:dev_T1 attempt:2"


def test_commit_node_without_changes_keeps_head(tmp_path: Path) -> None:
    """无改动不造空提交：head 与提交数都不变，最后一条提交仍属于上一次真正有改动的节点。"""
    ws = _workspace(tmp_path)
    ensure_repo(ws)
    (ws / "a.py").write_text("A = 1\n", encoding="utf-8")
    first = commit_node(ws, node_key="dev_T1", attempt_no=1)
    count = _count(ws)

    second = commit_node(ws, node_key="dev_T1", attempt_no=2)

    assert second == first
    assert _head(ws) == first
    assert _count(ws) == count
    assert _git(ws, "log", "-1", "--pretty=%s") == "node:dev_T1 attempt:1"


def test_two_commits_same_key_sha_relation(tmp_path: Path) -> None:
    """同 key 连续两次：第一次有新内容 → sha 变化，第二次无改动 → head 不变。"""
    ws = _workspace(tmp_path)
    ensure_repo(ws)

    (ws / "a.py").write_text("A = 1\n", encoding="utf-8")
    first = commit_node(ws, node_key="dev_T1", attempt_no=1)
    (ws / "b.py").write_text("B = 2\n", encoding="utf-8")
    second = commit_node(ws, node_key="dev_T1", attempt_no=2)
    third = commit_node(ws, node_key="dev_T1", attempt_no=3)

    assert second != first
    assert second == _head(ws)
    assert third == second
    assert _count(ws) == 3  # 首提交 + 两次真实节点提交


def test_commit_node_requires_repo(tmp_path: Path) -> None:
    """非 git 工作区提交节点产物 → NodeFailureError（不允许悄悄跳过留证）。"""
    ws = _workspace(tmp_path)

    with pytest.raises(NodeFailureError) as excinfo:
        commit_node(ws, node_key="dev_T1", attempt_no=1)

    assert "工作区没有 git 仓库" in str(excinfo.value)


def test_ensure_run_branch_namespace(tmp_path: Path) -> None:
    """运行分支名固定 ``orchestrator/<run_id>``，并真的切到该分支上。"""
    ws = _workspace(tmp_path)
    ensure_repo(ws)
    (ws / "a.py").write_text("A = 1\n", encoding="utf-8")

    result = ensure_run_branch(ws, "run_abc123")

    assert branch_for_run("run_abc123") == "orchestrator/run_abc123"
    assert result["branch"] == "orchestrator/run_abc123"
    assert _git(ws, "rev-parse", "--abbrev-ref", "HEAD") == "orchestrator/run_abc123"
    assert result["sha"] == _head(ws)
    assert result["sha"] == _git(ws, "rev-parse", "orchestrator/run_abc123")


def test_ensure_run_branch_is_idempotent(tmp_path: Path) -> None:
    """再次进入同一运行：不重复建分支，工作区没变时 sha 也不变。"""
    ws = _workspace(tmp_path)
    ensure_repo(ws)
    first = ensure_run_branch(ws, "run_abc123")

    second = ensure_run_branch(ws, "run_abc123")

    assert second == first
    assert _git(ws, "rev-parse", "--abbrev-ref", "HEAD") == "orchestrator/run_abc123"


def test_branch_for_run_rejects_bad_id() -> None:
    """空/非法 run_id 不能拼进分支名。"""
    with pytest.raises(NodeFailureError):
        branch_for_run("")
    with pytest.raises(NodeFailureError):
        branch_for_run("run with space")


def test_export_bundle_and_verify(tmp_path: Path) -> None:
    """export_bundle 产出 .bundle，且 ``git bundle verify`` 能通过。"""
    init_db()
    run_id = f"run-{tmp_path.name}"
    ws = workspace_dir(run_id)
    (ws / "main.py").write_text("print('hi')\n", encoding="utf-8")
    ensure_repo(ws)
    ensure_run_branch(ws, run_id)
    commit_node(ws, node_key="dev_T1", attempt_no=1)

    bundle = export_bundle(run_id)

    assert bundle.is_file()
    assert bundle.suffix == ".bundle"
    assert bundle == (run_dir(run_id) / "export.bundle").resolve()
    assert bundle.stat().st_size > 0
    assert "The bundle contains" in _git(ws, "bundle", "verify", str(bundle))


def test_export_bundle_honours_out_path(tmp_path: Path) -> None:
    """``out_path`` 指定时就导到那里，父目录自动创建。"""
    init_db()
    run_id = f"run-out-{tmp_path.name}"
    ws = workspace_dir(run_id)
    (ws / "main.py").write_text("print('hi')\n", encoding="utf-8")
    ensure_repo(ws)
    out = tmp_path / "nested" / "run.bundle"

    bundle = export_bundle(run_id, out)

    assert bundle == out.resolve()
    assert bundle.is_file()


def test_export_bundle_requires_repo(tmp_path: Path) -> None:
    """工作区不是 git 仓库 → NodeFailureError，消息点明原因。"""
    init_db()
    run_id = f"run-nogit-{tmp_path.name}"
    ws = workspace_dir(run_id)
    (ws / "main.py").write_text("print('hi')\n", encoding="utf-8")
    assert not (ws / ".git").exists()

    with pytest.raises(NodeFailureError) as excinfo:
        export_bundle(run_id)

    assert "工作区没有 git 仓库，无法导出 bundle" in str(excinfo.value)


def test_record_run_git_writes_run_config() -> None:
    """分支与 sha 落进 Run.config_json（复用现有 JSON 列，不新增表）。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=workflow_id, status="created", config_json={}))

    record_run_git(run_id, branch="orchestrator/xyz", sha="a" * 40)

    with session_scope() as s:
        stored = dict(s.get(Run, run_id).config_json or {})
    assert stored["workspace_git"] == {"branch": "orchestrator/xyz", "sha": "a" * 40}


def test_record_run_git_unknown_run() -> None:
    """运行不存在 → 硬失败，不吞掉。"""
    init_db()
    with pytest.raises(NodeFailureError):
        record_run_git("does-not-exist", branch="orchestrator/x", sha="b" * 40)
