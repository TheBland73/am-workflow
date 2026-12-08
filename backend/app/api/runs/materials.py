"""料面：列出与读取运行材料（写入端点因打桩留在门面）。"""

from __future__ import annotations

from fastapi import HTTPException

from app.config import settings
from app.engine.materials import (
    list_materials,
    read_material,
    total_chars,
)

from .run_payload import (
    _run_or_404,
    router,
)


@router.get("/runs/{run_id}/materials")
def list_run_materials(run_id: str) -> dict:
    _run_or_404(run_id)
    return {"items": list_materials(run_id), "total_chars": total_chars(run_id),
            "max_chars": settings.materials_max_chars}


@router.get("/runs/{run_id}/materials/{name}")
def read_run_material(run_id: str, name: str) -> dict:
    _run_or_404(run_id)
    try:
        return {"name": name, "content": read_material(run_id, name)}
    except FileNotFoundError as exc:
        raise HTTPException(404, "材料不存在") from exc
