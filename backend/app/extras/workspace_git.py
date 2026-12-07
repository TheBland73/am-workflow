"""工作区 git 化：初始化仓库、按节点提交、按运行建分支、导出 bundle。

约定（P1-1）：

- 所有 git 调用都走 ``_git()``：显式带 ``-c user.name=am-workflow -c user.email=am@local``，
  并且不读用户/系统 git 配置（``GIT_CONFIG_NOSYSTEM`` + 空全局配置）。既不污染用户的
  全局身份，也不会因为用户开了 ``commit.gpgsign`` 之类的配置让编排卡住。
- 任何 git 失败都抛 ``NodeFailureError(..., fatal=True)``：工作区里留不下可回溯的提交，
  这次运行的产物就没有证据，不允许静默降级成「当没这回事」。
- 提交信息是固定的：节点提交 ``node:<node_key> attempt:<n>``；没有改动就返回当前 head，
  **不造空提交**（``ensure_repo`` 的首提交是唯一例外：没有 HEAD 的仓库连 bundle 都导不出）。
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from app.artifacts.store import run_dir, workspace_dir
from app.db.base import session_scope
from app.db.models import Run
from app.engine.nodes.base import NodeFailureError

#: 提交身份：不读用户 git 配置，也不往全局配置里写东西。
_GIT_IDENTITY = ("-c", "user.name=am-workflow", "-c", "user.email=am@local")

#: 分支名只允许这些字符（run_id 正常是十六进制串，这里防的是调用方塞进奇怪字符）。
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


def _git(args: Sequence[str], cwd: Path, *, ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    """在 ``cwd`` 里跑一条 git 命令；退出码不在 ``ok`` 里就抛 ``NodeFailureError``。

    stderr 只取末尾 5 行：git 报错的第一段常常是无关的 hint，真正的原因在最后。
    """
    cmd = ["git", *_GIT_IDENTITY, *args]
    env = {
        **os.environ,
        # 隔离用户配置：身份由 -c 给，钩子/签名/别名一律不生效。
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        proc = subprocess.run(  # 固定 git + 参数列表，不经过 shell
            cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120, env=env, check=False,
        )
    except FileNotFoundError as exc:  # git 没装：这是环境缺失，硬失败而不是假成功
        raise NodeFailureError(f"找不到 git 可执行文件：{exc}", fatal=True) from exc
    except subprocess.TimeoutExpired as exc:
        raise NodeFailureError(f"git {' '.join(args)} 超时（120s）", fatal=True) from exc
    if proc.returncode not in ok:
        tail = " | ".join((proc.stderr or proc.stdout or "").strip().splitlines()[-5:])
        raise NodeFailureError(
            f"git {' '.join(args)} 失败（exit {proc.returncode}）：{tail or '无输出'}", fatal=True
        )
    return proc


def _is_repo(workspace: Path) -> bool:
    return (Path(workspace) / ".git").exists()


def _head(workspace: Path) -> str:
    return _git(["rev-parse", "HEAD"], workspace).stdout.strip()


def _has_head(workspace: Path) -> bool:
    proc = _git(["rev-parse", "--verify", "--quiet", "HEAD"], workspace, ok=(0, 1))
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _stage(workspace: Path) -> None:
    _git(["add", "-A", "--", "."], workspace)


def _staged_changes(workspace: Path) -> bool:
    """暂存区是否有改动：``diff --cached --quiet`` 退出码 1 才代表有差异。"""
    proc = _git(["diff", "--cached", "--quiet"], workspace, ok=(0, 1))
    return proc.returncode == 1


def _commit(workspace: Path, message: str, *, allow_empty: bool = False) -> str:
    args = ["commit", "-m", message]
    if allow_empty:
        args.insert(1, "--allow-empty")
    _git(args, workspace)
    return _head(workspace)


def ensure_repo(workspace: Path) -> str:
    """保证 ``workspace`` 是一个有首提交的 git 仓库，返回 head sha。

    已存在的仓库不重跑 ``git init``（否则会把当前分支重置回 main）；只是补一次首提交——
    没有 HEAD 的仓库既提交不了节点产物，也导不出 bundle。
    """
    ws = Path(workspace)
    ws.mkdir(parents=True, exist_ok=True)
    if not _is_repo(ws):
        _git(["init", "-b", "main"], ws)
    if not _has_head(ws):
        _stage(ws)
        # 首提交允许为空：这是唯一一条「没有改动也提交」的路径，见模块 docstring。
        return _commit(ws, "chore: 初始化工作区", allow_empty=True)
    return _head(ws)


def commit_node(workspace: Path, *, node_key: str, attempt_no: int) -> str:
    """把当前工作区改动提交成一条节点记录，返回新的 head sha；无改动返回当前 head。"""
    ws = Path(workspace)
    if not _is_repo(ws):
        raise NodeFailureError(f"工作区没有 git 仓库，无法提交节点产物：{ws}", fatal=True)
    if not _has_head(ws):
        _stage(ws)
        return _commit(ws, f"node:{node_key} attempt:{int(attempt_no)}", allow_empty=True)
    _stage(ws)
    if not _staged_changes(ws):
        return _head(ws)
    return _commit(ws, f"node:{node_key} attempt:{int(attempt_no)}")


# ---------------- 只读查询（交付证据用） ----------------
#
# 交付节点要把「这次到底交付了什么」写成可核对的事实，而不是让模型编一段话。
# 下面四个函数只读、不写仓库，也不抛「没有仓库」之外的异常：调用方自己决定缺信息时
# 怎么退化（交付节点会把它写成「未 git 化」而不是失败）。


def head_sha(workspace: Path) -> str:
    """当前 HEAD 的完整 sha；没有提交返回空串。"""
    ws = Path(workspace)
    if not _is_repo(ws) or not _has_head(ws):
        return ""
    return _head(ws)


def current_branch(workspace: Path) -> str:
    """当前分支名；游离 HEAD 返回空串。"""
    ws = Path(workspace)
    if not _is_repo(ws) or not _has_head(ws):
        return ""
    return _git(["branch", "--show-current"], ws).stdout.strip()


def is_dirty(workspace: Path) -> bool:
    """工作区是否有未提交改动（含未跟踪文件）。"""
    ws = Path(workspace)
    if not _is_repo(ws):
        return False
    return bool(_git(["status", "--porcelain"], ws).stdout.strip())


def recent_commits(workspace: Path, limit: int = 20) -> list[dict[str, str]]:
    """最近 ``limit`` 条提交，形如 ``[{"sha": 短 sha, "subject": 提交标题}]``。"""
    ws = Path(workspace)
    if not _is_repo(ws) or not _has_head(ws):
        return []
    proc = _git(
        ["log", f"-{max(1, int(limit))}", "--pretty=format:%h%x1f%s"],
        ws, ok=(0, 128),
    )
    commits: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        sha, _, subject = line.partition("\x1f")
        if sha.strip():
            commits.append({"sha": sha.strip(), "subject": subject.strip()})
    return commits


def branch_for_run(run_id: str) -> str:
    """一条运行的工作分支名。"""
    run_id = str(run_id or "").strip()
    if not run_id:
        raise NodeFailureError("run_id 为空，无法生成运行分支名", fatal=True)
    branch = f"orchestrator/{run_id}"
    if not _BRANCH_RE.match(branch):
        raise NodeFailureError(f"run_id 含非法分支字符：{run_id!r}", fatal=True)
    return branch


def ensure_run_branch(workspace: Path, run_id: str) -> dict:
    """建/切到 ``orchestrator/<run_id>`` 并把当前状态提交进去，返回 ``{"branch", "sha"}``。"""
    ws = Path(workspace)
    if not _is_repo(ws):
        raise NodeFailureError(f"工作区没有 git 仓库，无法建立运行分支：{ws}", fatal=True)
    if not _has_head(ws):
        _stage(ws)
        _commit(ws, "chore: 初始化工作区", allow_empty=True)
    branch = branch_for_run(run_id)
    exists = _git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], ws, ok=(0, 1)
    )
    if exists.returncode == 0:
        _git(["checkout", branch], ws)
    else:
        _git(["checkout", "-b", branch], ws)
    _stage(ws)
    if _staged_changes(ws):
        _commit(ws, f"run:{run_id} 建立工作分支")
    return {"branch": branch, "sha": _head(ws)}


def export_bundle(run_id: str, out_path: Path | None = None) -> Path:
    """把一条运行的整个工作区仓库导成 bundle，默认落在 ``runs/<run_id>/export.bundle``。"""
    ws = workspace_dir(run_id)
    if not _is_repo(ws):
        raise NodeFailureError("工作区没有 git 仓库，无法导出 bundle", fatal=True)
    target = Path(out_path) if out_path is not None else run_dir(run_id) / "export.bundle"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()  # git bundle create 不接受已存在的目标文件
    _git(["bundle", "create", str(target), "--all"], ws)
    return target.resolve()


def record_run_git(run_id: str, *, branch: str, sha: str) -> dict:
    """把分支与 sha 记进 ``runs.config_json``（复用现有 JSON 列，不新增表）。"""
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise NodeFailureError(f"运行不存在，无法记录工作区分支：{run_id}", fatal=True)
        config = dict(run.config_json or {})
        config["workspace_git"] = {"branch": branch, "sha": sha}
        run.config_json = config
    return {"branch": branch, "sha": sha}
