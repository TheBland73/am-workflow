"""每 run 一棵 git worktree（03 R10）。

默认关：`AM_WORKTREE_ISOLATION=0` 时本模块不会被建 run 路径调用，工作区仍是
`runs/<id>/workspace`。开启且没配 `delivery.repo_url` 时，从本仓 HEAD 开一棵
detached worktree，落盘在 `<存储根>/wt/<repo>-<run前8位>-<rand4>`，并用
`runs/<id>/workspace.ref` 指过去；`storage.workspace_dir()` 读这个指针，调用方
（dev / verify / delivery）不需要知道 worktree 的存在。

三条边界：

1. **git 串行**：worktree 共用主仓 `.git`，`add / remove / prune` 全部串行——进程内
   `threading.Lock` + `<存储根>/git.lock`（Windows `msvcrt.locking`、POSIX `fcntl.flock`）。
   单进程假设下内层锁已经够用，文件锁只防手工再开一个进程。
2. **push 路径不变**：默认仍走 `github_delivery` 的 clone + URL-token push；只有
   `AM_WORKTREE_PUSH=1` 才改用 `GIT_CONFIG_*` 环境注入 extraheader，token 不落
   `.git/config`、也不进 argv。
3. **回收只由 `am prune` 触发**：run 非终态、目录脏、或未满 `AM_WORKTREE_TTL_HOURS`
   的都不动；库不可用时 run 状态未知，也一律跳过（不按年龄与干净度猜）。删除后
   顺手清掉指向它的 `workspace.ref`。

命令行（am.mjs 的 `am prune` 转调）：

    python -m app.engine.worktree list
    python -m app.engine.worktree prune [--max-age-hours 24] [--force] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import string
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from app import storage
from app.config import settings

LOCK_NAME = "git.lock"
META_SUFFIX = ".worktree.json"
GIT_TIMEOUT_S = 60.0
_LOCK_TIMEOUT_S = 30.0
_PROCESS_LOCK = threading.Lock()
_NAME_ALPHABET = string.ascii_lowercase + string.digits


class WorktreeError(Exception):
    """worktree 建/删/prune 失败；message 直接回给调用方或命令行。"""


# ---------------- 路径与锁 ----------------


def worktree_root() -> Path:
    """worktree 的父目录：`<存储根>/wt`，随「存储设置」一起搬家。"""
    root = storage.storage_root() / "wt"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _git_lock_path() -> Path:
    return worktree_root().parent / LOCK_NAME


def _lock_file(fh, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    # Windows 的 msvcrt.locking 锁的是「当前位置起 n 字节」，空文件先补一个字节。
    fh.seek(0, os.SEEK_END)
    if fh.tell() == 0:
        fh.write(b"L")
        fh.flush()
    while True:
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise WorktreeError(f"等待 git 锁超时：{_git_lock_path()}") from None
            time.sleep(0.05)


def _unlock_file(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def git_lock(timeout_s: float = _LOCK_TIMEOUT_S) -> Iterator[None]:
    """进程内线程锁 + 跨进程文件锁；按同序获取，避免死锁。"""
    path = _git_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK, open(path, "a+b") as fh:
        _lock_file(fh, timeout_s)
        try:
            yield
        finally:
            _unlock_file(fh)


# ---------------- git 小工具 ----------------


def _run_git(cwd: Path, *args: str, timeout_s: float = GIT_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_s, check=False,
        )
    except FileNotFoundError as exc:
        raise WorktreeError("这台机器上没有 git，worktree 隔离需要命令行 git") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError(f"git {args[0]} 超过 {timeout_s:.0f}s 没结束") from exc


def _tail(proc: subprocess.CompletedProcess[str], action: str) -> str:
    text = (proc.stderr or proc.stdout or "").strip().splitlines()
    return f"{action}失败（退出码 {proc.returncode}）：" + (" | ".join(text[-4:]) or "（没有输出）")


def _rand4() -> str:
    return "".join(random.choice(_NAME_ALPHABET) for _ in range(4))


def _safe_repo_name(repo: Path) -> str:
    raw = repo.name.lower()
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in raw).strip("-")
    return cleaned or "repo"


def _now() -> datetime:
    return datetime.now(UTC)


def _now_iso() -> str:
    return _now().isoformat()


# ---------------- 元数据（放在 worktree 目录外，避免弄脏 git status） ----------------


def _meta_path(path: Path) -> Path:
    return path.with_name(path.name + META_SUFFIX)


def _write_meta(path: Path, meta: dict) -> None:
    _meta_path(path).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def read_meta(path: Path) -> dict:
    try:
        data = json.loads(_meta_path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _remove_meta(path: Path) -> None:
    with suppress(OSError):
        _meta_path(path).unlink()


# ---------------- 建 / 删 / 列出 ----------------


def create_worktree(run_id: str, *, repo_root: Path | None = None, base_sha: str | None = None) -> Path:
    """从 `repo_root` 的 `base_sha` 开一棵 detached worktree，并把 run 指过去。"""
    repo = Path(repo_root or settings.base_dir).resolve()
    if not (repo / ".git").exists():
        raise WorktreeError(f"不是 git 仓库：{repo}")
    base = (base_sha or os.environ.get("AM_WORKTREE_BASE") or "HEAD").strip()
    root = worktree_root()
    created: Path | None = None
    with git_lock():
        for _ in range(20):
            name = f"{_safe_repo_name(repo)}-{run_id[:8]}-{_rand4()}"
            candidate = root / name
            if candidate.exists():
                continue
            done = _run_git(repo, "worktree", "add", "--detach", "--quiet", str(candidate), base)
            if done.returncode != 0:
                raise WorktreeError(_tail(done, f"git worktree add {base}"))
            created = candidate
            break
        if created is None:
            raise WorktreeError("worktree 名字连续撞车 20 次，放弃")
        _write_meta(created, {
            "run_id": run_id, "repo": str(repo), "base": base,
            "created_at": _now_iso(), "path": str(created),
        })
    storage.set_workspace_ref(run_id, created)
    return created


def list_worktrees(repo_root: Path | None = None) -> list[dict[str, str]]:
    """解析 `git worktree list --porcelain`；git 不可用或不是仓库时返回空表。"""
    repo = Path(repo_root or settings.base_dir).resolve()
    done = _run_git(repo, "worktree", "list", "--porcelain")
    if done.returncode != 0:
        return []
    items: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in done.stdout.splitlines():
        if not line.strip():
            if current:
                items.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    if current:
        items.append(current)
    return items


def _clear_refs_to(path: Path) -> None:
    root = storage.storage_root()
    if not root.is_dir():
        return
    for child in root.iterdir():
        if not child.is_dir() or child.name == "wt":
            continue
        ref = storage.workspace_ref_path(child.name)
        try:
            raw = ref.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if raw and Path(raw) == path:
            ref.unlink(missing_ok=True)


def _remove(path: Path, repo: Path) -> None:
    done = _run_git(repo, "worktree", "remove", "--force", str(path))
    if done.returncode != 0 and path.exists():
        # 目录被手工删过 / 被占用：退到 rmtree + prune 管理条目
        shutil.rmtree(path, ignore_errors=True)
        _run_git(repo, "worktree", "prune")
    _remove_meta(path)
    _clear_refs_to(path)


def release_worktree(run_id: str, *, repo_root: Path | None = None, force: bool = True) -> bool:
    """按 run 的指针删掉它那棵 worktree；没有指针或（非 force 时）目录脏返回 False。"""
    path = storage.workspace_ref(run_id)
    if path is None or not path.exists():
        storage.clear_workspace_ref(run_id)
        return False
    if not force:
        status = _run_git(path, "status", "--porcelain")
        if status.returncode != 0 or status.stdout.strip():
            return False
    meta = read_meta(path)
    repo = Path(str(meta.get("repo") or repo_root or settings.base_dir)).resolve()
    with git_lock():
        _remove(path, repo)
        _run_git(repo, "worktree", "prune")
    storage.clear_workspace_ref(run_id)
    return True


# ---------------- 回收 ----------------


class _UnknownRunStatus:
    """库不可用：run 是否终态无从判断（与「行已删」的 None 区分）。"""

    def __repr__(self) -> str:
        return "RUN_STATUS_UNKNOWN"


RUN_STATUS_UNKNOWN = _UnknownRunStatus()


def _run_terminal(run_id: str) -> bool | _UnknownRunStatus | None:
    """True/False = 库里有这条 run；None = 行已被删；RUN_STATUS_UNKNOWN = 库不可用。"""
    if not run_id:
        return None
    try:
        from app.db.base import session_scope
        from app.db.models import Run
        from app.engine.run_status import TERMINAL

        with session_scope() as s:
            row = s.get(Run, run_id)
            return None if row is None else row.status in TERMINAL
    except Exception:  # 表还没建（首次启动）/ 库不可用：不能据此删除
        return RUN_STATUS_UNKNOWN


def _age_seconds(path: Path, meta: dict, now_ts: float) -> float:
    raw = str(meta.get("created_at") or "").strip()
    if raw:
        try:
            created = datetime.fromisoformat(raw)
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            return max(0.0, now_ts - created.timestamp())
        except ValueError:
            pass
    try:
        return max(0.0, now_ts - path.stat().st_mtime)
    except OSError:
        return 0.0


def _skip_reason(path: Path, meta: dict, now_ts: float, max_age_h: float) -> str:
    terminal = _run_terminal(str(meta.get("run_id") or ""))
    if terminal is RUN_STATUS_UNKNOWN:
        return "run_status_unknown"
    if terminal is False:
        return "run_not_terminal"
    if _age_seconds(path, meta, now_ts) < max_age_h * 3600:
        return "young"
    status = _run_git(path, "status", "--porcelain")
    if status.returncode != 0:
        return "not_a_worktree"
    if status.stdout.strip():
        return "dirty"
    return ""


def prune_worktrees(
    *, repo_root: Path | None = None, max_age_h: float | None = None,
    force: bool = False, dry_run: bool = False, now_ts: float | None = None,
) -> dict:
    """清掉「终态 + 干净 + 超过 TTL」的 worktree；force 跳过三道判定。"""
    repo = Path(repo_root or settings.base_dir).resolve()
    root = worktree_root()
    age_limit = settings.worktree_ttl_hours if max_age_h is None else float(max_age_h)
    stamp = time.time() if now_ts is None else float(now_ts)
    result: dict = {"removed": [], "skipped": [], "dry_run": dry_run}
    candidates = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    repos: set[Path] = {repo}
    for path in candidates:
        meta = read_meta(path)
        # worktree 记着自己从哪个仓开出来；存储根/主仓换过之后仍能删对地方。
        owner = Path(str(meta.get("repo") or repo)).resolve()
        reason = "" if force else _skip_reason(path, meta, stamp, age_limit)
        if reason:
            result["skipped"].append({"path": str(path), "reason": reason})
            continue
        result["removed"].append(str(path))
        if not dry_run:
            with git_lock():
                _remove(path, owner)
            repos.add(owner)
    if not dry_run:
        with git_lock():
            for owner in repos:
                _run_git(owner, "worktree", "prune")
    return result


# ---------------- 命令行 ----------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.engine.worktree", description="worktree 隔离的查看与回收")
    sub = parser.add_subparsers(dest="cmd", required=True)

    listing = sub.add_parser("list", help="列出当前仓的 worktree（每行一个路径）")
    listing.add_argument("--repo", default="")

    prune = sub.add_parser("prune", help="清掉终态、干净且超过 TTL 的 worktree")
    prune.add_argument("--repo", default="")
    prune.add_argument("--max-age-hours", type=float, default=None)
    prune.add_argument("--force", action="store_true")
    prune.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    repo = Path(args.repo) if args.repo else None
    if args.cmd == "list":
        for item in list_worktrees(repo):
            print(item.get("worktree", ""))
        return 0
    try:
        result = prune_worktrees(
            repo_root=repo, max_age_h=args.max_age_hours,
            force=args.force, dry_run=args.dry_run,
        )
    except WorktreeError as exc:
        print(f"[x] {exc}")
        return 1
    prefix = "[dry-run] " if result["dry_run"] else ""
    for path in result["removed"]:
        print(f"{prefix}removed {path}")
    for item in result["skipped"]:
        print(f"kept {item['path']}（{item['reason']}）")
    print(f"[ok] worktree {prefix}removed {len(result['removed'])} / kept {len(result['skipped'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
