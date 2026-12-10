"""``AM_WORKTREE_PUSH`` 端到端：真实 worktree → 真实 git push → 本地裸仓（交付仓）。

``test_worktree.py::test_worktree_push_injects_token_via_env`` 用 mock 的 ``_git``
只验了 argv/env 的形状；``e2e_demo.py`` 没有配置 delivery 仓，所以灰度矩阵 S19
一直把该开关标成「不覆盖（没有交付仓）」。

这里补上这一层：从源仓开一棵真实 detached worktree（与主仓共用 ``.git/config``），
提交后由 ``github_delivery.push_branch`` 真的推到本地裸仓；裸仓的 ``pre-receive``
钩子把 push 子进程的环境写下来。开关打开时凭据只出现在 ``GIT_CONFIG_*`` 里、
共享配置无残留；开关关闭时同一路径不注入这组变量，仍能推送。
"""
from __future__ import annotations

import base64
import shutil
import subprocess
from pathlib import Path

import pytest

from app import storage
from app.config import settings
from app.engine import github_delivery, worktree

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="需要命令行 git")

TOKEN = "sekrit-worktree-push"
BRANCH = "feature/worktree-push"
HOOK_ENV = "AM_PUSH_HOOK_ENV"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo),
         "-c", "user.name=test", "-c", "user.email=test@example.com",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )


@pytest.fixture()
def source_repo(tmp_path: Path) -> Path:
    path = tmp_path / "source-repo"
    path.mkdir()
    assert _git(path, "init", "-q").returncode == 0
    (path / "readme.md").write_text("base\n", encoding="utf-8")
    assert _git(path, "add", "-A").returncode == 0
    assert _git(path, "commit", "-q", "-m", "base").returncode == 0
    return path


@pytest.fixture()
def storage_root(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "runs"
    monkeypatch.setattr(storage, "storage_root", lambda refresh=False: root)
    return root


@pytest.fixture()
def delivery_repo(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """本地裸仓充当真实交付仓；``pre-receive`` 把 push 进程的环境落盘。"""
    bare = tmp_path / "delivery.git"
    assert _git(tmp_path, "init", "-q", "--bare", str(bare)).returncode == 0
    hook_env = tmp_path / "push-hook.env"
    hook = bare / "hooks" / "pre-receive"
    hook.write_bytes(
        b'#!/bin/sh\nenv > "$AM_PUSH_HOOK_ENV"\n'
    )
    hook.chmod(0o755)
    monkeypatch.setenv(HOOK_ENV, hook_env.as_posix())
    return bare, hook_env


def _push_to_delivery(bare: Path, workspace: Path, monkeypatch) -> None:
    """把 ``Repo.https`` 指到本地裸仓：开关逻辑在 ``push_branch``，不在 URL 解析。"""
    monkeypatch.setattr(
        github_delivery.Repo, "https", property(lambda self: str(bare)),
    )
    github_delivery.push_branch(
        workspace, github_delivery.Repo("owner", "name"), BRANCH, token_value=TOKEN,
    )


def _commit_change(workspace: Path) -> str:
    (workspace / "change.txt").write_text("worktree push\n", encoding="utf-8")
    assert _git(workspace, "add", "-A").returncode == 0
    assert _git(workspace, "commit", "-q", "-m", "worktree change").returncode == 0
    return _git(workspace, "rev-parse", "HEAD").stdout.strip()


def _shared_config(source_repo: Path) -> str:
    return (source_repo / ".git" / "config").read_text(encoding="utf-8")


def test_switch_on_pushes_via_env_without_touching_shared_config(
    source_repo: Path, storage_root: Path, delivery_repo: tuple[Path, Path], monkeypatch,
) -> None:
    """``AM_WORKTREE_PUSH=1``：真实 push 到交付仓，token 只活在 ``GIT_CONFIG_*``。"""
    bare, hook_env = delivery_repo
    monkeypatch.setattr(settings, "worktree_push", True)
    workspace = worktree.create_worktree("pushon000001", repo_root=source_repo)
    sha = _commit_change(workspace)

    _push_to_delivery(bare, workspace, monkeypatch)

    assert _git(bare, "rev-parse", f"refs/heads/{BRANCH}").stdout.strip() == sha
    env_text = hook_env.read_text(encoding="utf-8")
    assert "GIT_CONFIG_KEY_0=http.extraheader" in env_text
    assert "GIT_CONFIG_VALUE_0=AUTHORIZATION: basic " in env_text
    encoded = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    assert encoded in env_text
    # worktree 与主仓共用 .git/config：token 绝不能落进去。
    config = _shared_config(source_repo)
    assert "extraheader" not in config
    assert TOKEN not in config
    assert encoded not in config


def test_switch_off_keeps_git_config_env_clean_and_still_pushes(
    source_repo: Path, storage_root: Path, delivery_repo: tuple[Path, Path], monkeypatch,
) -> None:
    """``AM_WORKTREE_PUSH=0``：同一路径不注入 ``GIT_CONFIG_*``，默认交付仍能完成。"""
    bare, hook_env = delivery_repo
    monkeypatch.setattr(settings, "worktree_push", False)
    for name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"):
        monkeypatch.delenv(name, raising=False)
    workspace = worktree.create_worktree("pushoff00001", repo_root=source_repo)
    sha = _commit_change(workspace)

    _push_to_delivery(bare, workspace, monkeypatch)

    assert _git(bare, "rev-parse", f"refs/heads/{BRANCH}").stdout.strip() == sha
    env_text = hook_env.read_text(encoding="utf-8")
    assert "GIT_CONFIG_KEY_0=" not in env_text
    assert "GIT_CONFIG_COUNT=" not in env_text
    config = _shared_config(source_repo)
    assert TOKEN not in config
    assert "extraheader" not in config
