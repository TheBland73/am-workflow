"""worktree 隔离（03 R10）：建树、指针、串行锁、回收与 push 凭据路径。"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app import storage
from app.config import Settings
from app.engine import github_delivery, run_create, worktree

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="需要命令行 git")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo),
         "-c", "user.name=test", "-c", "user.email=test@example.com",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "demo-repo"
    path.mkdir()
    assert _git(path, "init", "-q").returncode == 0
    (path / "readme.md").write_text("base\n", encoding="utf-8")
    assert _git(path, "add", "-A").returncode == 0
    assert _git(path, "commit", "-q", "-m", "base").returncode == 0
    return path


@pytest.fixture()
def runs(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "runs"
    monkeypatch.setattr(storage, "storage_root", lambda refresh=False: root)
    return root


def _head(path: Path) -> str:
    return _git(path, "rev-parse", "HEAD").stdout.strip()


def test_create_points_workspace_dir_at_detached_tree(repo: Path, runs: Path) -> None:
    base = _head(repo)
    path = worktree.create_worktree("abcdef123456", repo_root=repo)

    assert path.parent == runs / "wt"
    assert re.fullmatch(r"demo-repo-[0-9a-f]{8}-[a-z0-9]{4}", path.name)
    assert _head(path) == base
    assert _git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "HEAD"
    assert storage.workspace_dir("abcdef123456") == path
    meta = worktree.read_meta(path)
    assert meta["run_id"] == "abcdef123456"
    assert meta["repo"] == str(repo.resolve())


def test_workspace_dir_falls_back_without_ref(repo: Path, runs: Path) -> None:
    assert storage.workspace_dir("missing00001") == runs / "missing00001" / "workspace"


def test_concurrent_creates_are_serialized(repo: Path, runs: Path) -> None:
    run_ids = [f"run{i:09d}" for i in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda rid: worktree.create_worktree(rid, repo_root=repo), run_ids))

    assert len(set(paths)) == 4
    listed = worktree.list_worktrees(repo)
    assert len(listed) == 5  # 主仓 + 4 棵


def test_prune_only_removes_clean_old_worktrees(repo: Path, runs: Path) -> None:
    now = time.time()
    young = worktree.create_worktree("young0000001", repo_root=repo)
    old = worktree.create_worktree("old000000001", repo_root=repo)
    dirty = worktree.create_worktree("dirty0000001", repo_root=repo)
    (dirty / "scratch.txt").write_text("未提交\n", encoding="utf-8")

    def _age(path: Path, hours: float) -> None:
        meta = worktree.read_meta(path)
        meta["created_at"] = datetime.fromtimestamp(now - hours * 3600, UTC).isoformat()
        worktree._write_meta(path, meta)

    _age(young, 1)
    _age(old, 25)
    _age(dirty, 25)

    result = worktree.prune_worktrees(repo_root=repo, max_age_h=24, now_ts=now)

    assert result["removed"] == [str(old)]
    reasons = {item["reason"] for item in result["skipped"]}
    assert reasons == {"young", "dirty"}
    assert not old.exists()
    assert young.exists() and dirty.exists()
    assert storage.workspace_ref("old000000001") is None
    assert len(worktree.list_worktrees(repo)) == 3  # 主仓 + young + dirty


def test_prune_skips_active_run(repo: Path, runs: Path, monkeypatch) -> None:
    path = worktree.create_worktree("active000001", repo_root=repo)
    meta = worktree.read_meta(path)
    meta["created_at"] = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
    worktree._write_meta(path, meta)
    monkeypatch.setattr(worktree, "_run_terminal", lambda run_id: False if run_id else None)

    result = worktree.prune_worktrees(repo_root=repo, max_age_h=24)

    assert result["removed"] == []
    assert result["skipped"][0]["reason"] == "run_not_terminal"


def test_prune_dry_run_keeps_everything(repo: Path, runs: Path) -> None:
    path = worktree.create_worktree("dryrun000001", repo_root=repo)
    result = worktree.prune_worktrees(repo_root=repo, force=True, dry_run=True)

    assert result["removed"] == [str(path)]
    assert path.exists()


def test_release_worktree_clears_ref(repo: Path, runs: Path) -> None:
    path = worktree.create_worktree("release00001", repo_root=repo)

    assert worktree.release_worktree("release00001", repo_root=repo) is True
    assert not path.exists()
    assert storage.workspace_ref("release00001") is None


def test_release_worktree_respects_dirty_when_not_forced(repo: Path, runs: Path) -> None:
    path = worktree.create_worktree("dirtyrel0001", repo_root=repo)
    (path / "scratch.txt").write_text("未提交\n", encoding="utf-8")

    assert worktree.release_worktree("dirtyrel0001", repo_root=repo, force=False) is False
    assert path.exists()
    assert worktree.release_worktree("dirtyrel0001", repo_root=repo, force=True) is True


def test_worktree_push_injects_token_via_env(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[list[str], dict[str, str] | None]] = []

    def fake_git(args, cwd, *, env=None):
        calls.append((args, env))
        return ""

    monkeypatch.setattr(github_delivery, "_git", fake_git)
    monkeypatch.setattr(github_delivery.settings, "worktree_push", True)

    github_delivery.push_branch(
        tmp_path, github_delivery.Repo("owner", "name"), "feature/x", token_value="sekrit",
    )

    args, env = calls[0]
    assert "sekrit" not in " ".join(args)
    assert env is not None
    assert env["GIT_CONFIG_KEY_0"] == "http.extraheader"
    assert "sekrit" not in json.dumps(env)
    encoded = env["GIT_CONFIG_VALUE_0"].rsplit(" ", 1)[-1]
    assert base64.b64decode(encoded) == b"x-access-token:sekrit"


def test_seed_workspace_creates_worktree_when_enabled(repo: Path, runs: Path, monkeypatch) -> None:
    monkeypatch.setattr(run_create.settings, "worktree_isolation", True)
    monkeypatch.setattr(run_create.settings, "base_dir", repo)

    run_create._seed_workspace("seeded000001", {})

    path = storage.workspace_ref("seeded000001")
    assert path is not None and path.is_dir()
    assert path.parent == runs / "wt"


def test_seed_workspace_prefers_delivery_clone(repo: Path, runs: Path, monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(run_create.settings, "worktree_isolation", True)
    monkeypatch.setattr(run_create.settings, "base_dir", repo)
    monkeypatch.setattr(
        github_delivery, "seed_workspace",
        lambda workspace, repo_url: calls.append(repo_url) or {"repo": repo_url},
    )

    run_create._seed_workspace("seeded000002", {"delivery": {"repo_url": "owner/name"}})

    assert calls == ["owner/name"]
    assert storage.workspace_ref("seeded000002") is None


def test_s19_switches_default_off(monkeypatch) -> None:
    for name in ("AM_WORKTREE_ISOLATION", "AM_WORKTREE_PUSH", "AM_WORKTREE_TTL_HOURS"):
        monkeypatch.delenv(name, raising=False)

    fresh = Settings()

    assert fresh.worktree_isolation is False
    assert fresh.worktree_push is False
    assert fresh.worktree_ttl_hours == 24
