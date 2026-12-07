"""存储设置：运行数据放在哪个文件夹，以及组会记录的文件化。

- 全局一个**存储根目录**，一条 run 一个文件夹：`<根>/<run_id>/{artifacts,records,workspace,logs}`
- 组会记录（发言全文、门账本、索引）在每次发言/门决定后自动同步到 `records/`
- 这里给界面提供「改目录 / 打开目录 / 看落盘情况」三个动作；`records/` 只落盘，
  网页端不再列文件、不导出、不读单文件（要看得去资源管理器）
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import storage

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

