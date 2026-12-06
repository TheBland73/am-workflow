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

import os
import shutil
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
    """探针：能不能在这个目录里建文件。

    刻意**不走** ``app.artifacts.writer``：这一步要在存储根可能还没定下来、数据库可能还没起来的
    时候跑，写台账会把「能不能写盘」变成「能不能连库」。所以只用裸 fd——与写入层内部同一套 API，
    但不进台账（探针本来也不是产物）。
    """
    probe = path / ".am-write-probe"
    try:
        path.mkdir(parents=True, exist_ok=True)
        handle = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            os.write(handle, b"ok")
        finally:
            os.close(handle)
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


def workspace_dir(run_id: str) -> Path:
    return sub_dir(run_id, "workspace")


def logs_dir(run_id: str) -> Path:
    return sub_dir(run_id, "logs")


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
    "workspace_dir",
    "writable",
]
