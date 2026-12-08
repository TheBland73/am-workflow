"""存储设置：运行数据放在哪个文件夹，以及组会记录的文件化。

- 全局一个**存储根目录**，一条 run 一个文件夹：`<根>/<run_id>/{artifacts,records,workspace,logs}`
- 组会记录（发言全文、门账本、索引）在每次发言/门决定后自动同步到 `records/`
- 这里同时给界面提供「改目录 / 打开目录 / 看记录 / 导出记录」四个动作
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import records, storage
from app.db.base import session_scope
from app.db.models import Run

router = APIRouter(tags=["storage"])


class RootIn(BaseModel):
    root: str
    migrate: bool = False


class RevealIn(BaseModel):
    path: str | None = None


def _opened(path: Path) -> bool:
    """在资源管理器里打开目录（本机应用，仅 Windows 走 startfile）。"""
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except OSError:
        return False


@router.get("/storage")
def get_storage() -> dict:
    return storage.describe()


@router.put("/storage")
def put_storage(body: RootIn) -> dict:
    # 先记住老目录：set_root 之后 storage_root() 就指向新目录了
    old_root = storage.storage_root(refresh=True)
    try:
        new_root = storage.set_root(body.root)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    moved = None
    if body.migrate:
        try:
            moved = storage.migrate(new_root, old_root)
        except OSError as exc:
            raise HTTPException(400, f"搬目录失败：{exc.strerror or exc}") from exc
    data = storage.describe()
    if moved is not None:
        data["migrated"] = moved
    return data


@router.post("/storage/reset")
def reset_storage() -> dict:
    storage.reset_root()
    return storage.describe()


@router.post("/storage/reveal")
def reveal(body: RevealIn) -> dict:
    root = storage.storage_root()
    raw = (body.path or "").strip()
    path = Path(raw) if raw else root
    if not path.is_absolute():
        path = root / raw if raw else root
    if not storage.is_inside(path, root) and not storage.is_inside(path, Path("data").resolve()):
        raise HTTPException(400, "只能打开存储目录里面的路径")
    if not path.exists():
        raise HTTPException(404, f"目录不存在：{path}")
    target = path if path.is_dir() else path.parent
    return {"opened": _opened(target), "path": str(target)}


@router.get("/group-meetings/{run_id}/storage")
def group_storage(run_id: str) -> dict:
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "组会不存在")
    dirs = storage.ensure_run_dirs(run_id)
    root = storage.storage_root()
    artifacts = []
    art_dir = Path(dirs["artifacts"])
    for item in sorted(art_dir.glob("*")):
        if item.is_file():
            stat = item.stat()
            artifacts.append({
                "name": item.name,
                "bytes": stat.st_size,
                "updated_at": stat.st_mtime,
                "path": str(item),
            })
    return {
        "run_id": run_id,
        "root": str(root),
        "dir": str(storage.run_dir(run_id)),
        "dirs": dirs,
        "records": records.list_files(run_id),
        "artifacts": artifacts,
        "bytes": storage.dir_size(storage.run_dir(run_id)),
    }


@router.post("/group-meetings/{run_id}/records/export")
def export_records(run_id: str) -> dict:
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "组会不存在")
    try:
        result = records.sync_run(run_id, force=True)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    result["records"] = records.list_files(run_id)
    return result


@router.get("/group-meetings/{run_id}/records/{name}")
def read_record(run_id: str, name: str) -> dict:
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(400, "文件名不合法")
    path = storage.records_dir(run_id) / name
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "记录文件不存在")
    if path.stat().st_size > 2_000_000:
        raise HTTPException(413, "这个记录文件太大，请在本地打开")
    return {
        "name": name,
        "path": str(path),
        "content": path.read_text(encoding="utf-8", errors="replace"),
    }
