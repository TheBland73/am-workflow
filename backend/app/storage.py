"""运行数据的落盘位置（设计补充）。

约定：所有 run 的东西都放在同一个**存储根目录**下，一条 run 一个文件夹：

    <根>/<run_id>/artifacts   工件（proposal / requirement / design / task / changelog …）
    <根>/<run_id>/records     组会记录（发言全文、门账本、README 索引）
    <根>/<run_id>/workspace   节点隔离工作区（dev 写代码、verify 跑测试）
    <根>/<run_id>/logs        该 run 的附加日志

根目录可以在界面上改（`app_settings` 表里的 `storage_root`），默认沿用历史布局
`<repo>/runs`，所以老 run 不受影响；改完只影响之后的读写。
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

from app.config import settings
from app.db.base import session_scope
from app.db.models import AppSetting

STORAGE_ROOT_KEY = "storage_root"
RUN_SUBDIRS = ("artifacts", "records", "workspace", "logs")

DIR_LABEL = {
    "artifacts": "工件",
    "records": "组会记录",
    "workspace": "隔离工作区",
    "logs": "日志",
}

# 读根目录会走一次 DB；每条发言写记录时会用到，给个短 TTL 缓存省点查询。
_cache: tuple[float, Path] | None = None
_CACHE_TTL_S = 3.0


def default_root() -> Path:
    """没配置时用的根目录：沿用 `<repo>/runs`（AM_RUNS_DIR 仍可覆盖默认值）。"""
    return settings.runs_dir


def resolve_root(value: str | None) -> Path:
    """把用户填的路径变成本机绝对路径：支持 ~、环境变量、相对仓库根。"""
    raw = (value or "").strip()
    if not raw:
        return default_root()
    path = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not path.is_absolute():
        path = settings.base_dir / path
    return path


def _stored_root() -> str | None:
    try:
        with session_scope() as s:
            row = s.get(AppSetting, STORAGE_ROOT_KEY)
            return (row.value or "").strip() if row else None
    except Exception:  # 表还没建好（首次启动）时退回默认值
        return None


def storage_root(refresh: bool = False) -> Path:
    global _cache
    now = time.monotonic()
    if not refresh and _cache and now - _cache[0] < _CACHE_TTL_S:
        return _cache[1]
    root = resolve_root(_stored_root())
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        root = default_root()
        root.mkdir(parents=True, exist_ok=True)
    _cache = (now, root)
    return root


def writable(path: Path) -> tuple[bool, str]:
    probe = path / ".am-write-probe"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True, ""
    except OSError as exc:
        return False, (exc.strerror or str(exc))


def set_root(raw: str) -> Path:
    """改存储根目录；先验证能建、能写，再落库。"""
    global _cache
    if not (raw or "").strip():
        raise ValueError("存储目录不能为空")
    path = resolve_root(raw)
    ok, reason = writable(path)
    if not ok:
        raise ValueError(f"这个目录用不了：{path}（{reason}）")
    with session_scope() as s:
        row = s.get(AppSetting, STORAGE_ROOT_KEY)
        if row:
            row.value = str(path)
        else:
            s.add(AppSetting(key=STORAGE_ROOT_KEY, value=str(path)))
    _cache = (time.monotonic(), path)
    return path


def reset_root() -> Path:
    """恢复默认根目录（删掉设置项，不做文件搬迁）。"""
    global _cache
    with session_scope() as s:
        row = s.get(AppSetting, STORAGE_ROOT_KEY)
        if row:
            s.delete(row)
    _cache = None
    return storage_root(refresh=True)


def run_dir(run_id: str, root: Path | None = None) -> Path:
    return (root or storage_root()) / run_id


def sub_dir(run_id: str, name: str) -> Path:
    path = run_dir(run_id) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def artifacts_dir(run_id: str) -> Path:
    return sub_dir(run_id, "artifacts")


def records_dir(run_id: str) -> Path:
    return sub_dir(run_id, "records")


_WORKSPACE_REF = "workspace.ref"


def workspace_ref_path(run_id: str) -> Path:
    """worktree 指针文件：内容是那棵 worktree 的绝对路径（S19 · 03 R10）。"""
    return run_dir(run_id) / _WORKSPACE_REF


def set_workspace_ref(run_id: str, path: Path) -> Path:
    """把 run 的工作区指到一棵 worktree；必须先建好目录再调用。"""
    ref = workspace_ref_path(run_id)
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text(str(Path(path).resolve()), encoding="utf-8")
    return ref


def workspace_ref(run_id: str) -> Path | None:
    try:
        raw = workspace_ref_path(run_id).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(raw) if raw else None


def clear_workspace_ref(run_id: str) -> None:
    import contextlib

    with contextlib.suppress(OSError):
        workspace_ref_path(run_id).unlink()


def workspace_dir(run_id: str) -> Path:
    """工作区路径：worktree 指针有效时用它，否则退回 `<run>/workspace`。

    指针只在 `AM_WORKTREE_ISOLATION=1` 的建 run 路径上写；默认关，行为与旧版一致。
    指针指向的目录被 prune 掉后自动退回旧布局，调用方不需要知道 worktree 的存在。
    """
    ref = workspace_ref(run_id)
    if ref is not None and ref.is_dir():
        return ref
    return sub_dir(run_id, "workspace")


def logs_dir(run_id: str) -> Path:
    return sub_dir(run_id, "logs")


# ---------------- 工作区 git（S14 · 02 C7） ----------------
# 工作区 git 化只在 AM_WORKSPACE_ROLLBACK=git 时发生；关掉后这些函数全部退回
# “没有仓库”的答案，调用方（快照 / 回滚）只走状态路径，不碰磁盘。
_GIT_TIMEOUT_S = 30
_TEST_FILE_PATTERNS = ("test_*.py", "*_test.py")
_GITIGNORE = "__pycache__/\n*.pyc\n.pytest_cache/\nnode_modules/\n"


def workspace_git_enabled() -> bool:
    return str(getattr(settings, "workspace_rollback", "off") or "").strip().lower() == "git"


def _git(workspace: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(workspace), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=_GIT_TIMEOUT_S, check=False,
    )


def _git_commit(workspace: Path, message: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(workspace),
         "-c", "user.name=am", "-c", "user.email=am@local",
         "commit", "-q", "--allow-empty", "-m", message],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=_GIT_TIMEOUT_S, check=False,
    )


def _ensure_workspace_repo(workspace: Path) -> bool:
    """懒初始化工作区仓库；已有 .git 的工作区一字不动。git 不可用时返回 False。"""
    if (workspace / ".git").exists():
        return True
    workspace.mkdir(parents=True, exist_ok=True)
    initialized = _git(workspace, "init", "-q")
    if initialized.returncode != 0:
        return False
    gitignore = workspace / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(_GITIGNORE, encoding="utf-8")
    _git(workspace, "add", "-A")
    return _git_commit(workspace, "epoch0: baseline").returncode == 0


def workspace_git_head(run_id: str) -> str | None:
    """工作区当前 HEAD；没有 git 仓库时返回 None（快照里照实记空）。"""
    workspace = workspace_dir(run_id)
    if not (workspace / ".git").exists():
        return None
    proc = _git(workspace, "rev-parse", "HEAD")
    head = proc.stdout.strip()
    return head if proc.returncode == 0 and head else None


def workspace_commit(run_id: str, *, epoch: int, message: str) -> str | None:
    """一次提交 + 一条 rescue ref（refs/rescue/<run>/<epoch>）；未开启时返回 None。"""
    if not workspace_git_enabled():
        return None
    workspace = workspace_dir(run_id)
    if not _ensure_workspace_repo(workspace):
        return None
    _git(workspace, "add", "-A")
    if _git_commit(workspace, message).returncode != 0:
        return None
    head = workspace_git_head(run_id)
    if head:
        _git(workspace, "update-ref", f"refs/rescue/{run_id}/{int(epoch)}", head)
    return head


def workspace_rewind(run_id: str, sha: str, *, epoch: int = 0) -> dict:
    """回滚工作区到 ``sha``：回滚前先钉 rescue ref，回不来也能取证。

    返回结构化结果（不抛异常）：``ok`` 为假时调用方保留状态回滚并记录原因。
    """
    if not workspace_git_enabled():
        return {"ok": False, "reason": "workspace_rollback_off"}
    workspace = workspace_dir(run_id)
    if not (workspace / ".git").exists():
        return {"ok": False, "reason": "no_git_repo"}
    if not sha or _git(workspace, "cat-file", "-e", f"{sha}^{{commit}}").returncode != 0:
        return {"ok": False, "reason": "rescue_sha_missing", "sha": sha}
    previous = workspace_git_head(run_id)
    rescue_ref = f"refs/rescue/{run_id}/pre-{int(epoch) or int(time.time())}"
    if previous:
        _git(workspace, "update-ref", rescue_ref, previous)
    reset = _git(workspace, "reset", "--hard", sha)
    clean = _git(workspace, "clean", "-fdx", "-e", ".gitignore")
    status = _git(workspace, "status", "--porcelain")
    ok = reset.returncode == 0 and clean.returncode == 0
    return {
        "ok": ok,
        "head": workspace_git_head(run_id),
        "previous": previous,
        "rescue_ref": rescue_ref,
        "clean": ok and not status.stdout.strip(),
        "reason": "" if ok else (reset.stderr or clean.stderr or "").strip()[:300],
    }


def test_files_digest(run_id: str) -> str | None:
    """工作区测试文件的整体指纹（路径 + 逐字节 SHA-256）；没有测试文件返回 None。

    检查点用它记录“回滚前测试长什么样”，与 ``specs/acceptance`` 的规划期哈希互补：
    那边管规划期登记，这边管运行期工作区。
    """
    workspace = workspace_dir(run_id)
    if not workspace.is_dir():
        return None
    entries: list[tuple[str, str]] = []
    for path in sorted(workspace.rglob("*.py")):
        rel = path.relative_to(workspace)
        if ".git" in rel.parts:
            continue
        if not any(fnmatch.fnmatch(path.name, pattern) for pattern in _TEST_FILE_PATTERNS):
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
        entries.append((rel.as_posix(), digest))
    if not entries:
        return None
    payload = "".join(f"{rel}\0{sha}\n" for rel, sha in sorted(entries))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def ensure_run_dirs(run_id: str) -> dict[str, str]:
    return {name: str(sub_dir(run_id, name)) for name in RUN_SUBDIRS}


def is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                continue
    return total


def describe() -> dict:
    root = storage_root(refresh=True)
    ok, reason = writable(root)
    exists = root.exists()
    disk = shutil.disk_usage(root if exists else root.parent)
    runs = []
    if exists:
        for item in sorted(root.iterdir(), key=lambda p: p.name):
            if item.is_dir() and item.name != ".am-write-probe":
                runs.append({"run_id": item.name, "bytes": dir_size(item)})
    # 四个子目录各自的占用：页面上按目录摊开看，比一个总数有用
    dirs = []
    for name in RUN_SUBDIRS:
        total = 0
        files = 0
        for run in runs:
            sub = root / run["run_id"] / name
            if sub.is_dir():
                total += dir_size(sub)
                files += sum(1 for _ in sub.rglob("*") if _.is_file())
        dirs.append({"key": name, "label": DIR_LABEL.get(name, name),
                     "bytes": total, "files": files})
    return {
        "root": str(root),
        "default_root": str(default_root()),
        "base_dir": str(settings.base_dir),
        "exists": exists,
        "writable": ok,
        "reason": reason,
        "disk_free": disk.free,
        "runs": runs,
        "dirs": dirs,
        "layout": "<root>/<run_id>/{" + ",".join(RUN_SUBDIRS) + "}",
    }


def migrate(new_root: Path, old_root: Path | None = None) -> dict:
    """把现有 run 文件夹搬到新根目录（同名不覆盖，只搬缺失的）。

    `old_root` 必须由调用方在**改设置之前**取好：一旦 set_root 落库，
    storage_root() 返回的就是新目录，那时候再读就什么都搬不动了。
    """
    global _cache
    if old_root is None:
        old_root = storage_root(refresh=True)
    new_root.mkdir(parents=True, exist_ok=True)
    moved: list[str] = []
    skipped: list[str] = []
    if old_root.resolve() == new_root.resolve():
        return {"moved": moved, "skipped": skipped, "root": str(new_root)}
    for item in sorted(old_root.iterdir()):
        if not item.is_dir():
            continue
        target = new_root / item.name
        if target.exists():
            skipped.append(item.name)
            continue
        shutil.move(str(item), str(target))
        moved.append(item.name)
    _cache = None
    return {"moved": moved, "skipped": skipped, "root": str(new_root)}


__all__ = [
    "RUN_SUBDIRS",
    "STORAGE_ROOT_KEY",
    "artifacts_dir",
    "default_root",
    "describe",
    "dir_size",
    "ensure_run_dirs",
    "is_inside",
    "logs_dir",
    "migrate",
    "records_dir",
    "reset_root",
    "resolve_root",
    "run_dir",
    "set_root",
    "storage_root",
    "test_files_digest",
    "workspace_commit",
    "workspace_dir",
    "workspace_git_enabled",
    "workspace_git_head",
    "workspace_rewind",
    "writable",
]
