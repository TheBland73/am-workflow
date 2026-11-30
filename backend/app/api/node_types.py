"""节点类型注册表 API。

- GET  /node-types            列出类型（可按 kind 过滤，默认不含停用）
- GET  /node-types/palette    给画布调色板用的聚合视图（分组 + 原语 + 类别）
- GET  /node-types/{key}      单个类型（含端口与配置 schema）
- POST /node-types            用户自建类型（executor_key 必须在白名单内）
- PATCH /node-types/{key}     改声明（内置类型改后标记为“已自定义”，升级不覆盖）
- DELETE /node-types/{key}    删除自建类型；内置类型只能停用
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.engine.node_types import (
    NodeTypeError,
    create_type,
    delete_type,
    get_type,
    list_types,
    palette,
    update_type,
)

router = APIRouter()


class NodeTypeIn(BaseModel):
    type_key: str | None = None
    name: str
    kind: str = "exec"
    executor_key: str
    description: str = ""
    inputs: list[dict] = Field(default_factory=list)
    outputs: list[dict] = Field(default_factory=list)
    config: list[dict] = Field(default_factory=list)
    ui: dict = Field(default_factory=dict)


class NodeTypePatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    executor_key: str | None = None
    description: str | None = None
    inputs: list[dict] | None = None
    outputs: list[dict] | None = None
    config: list[dict] | None = None
    ui: dict | None = None
    enabled: bool | None = None


def _fail(error: NodeTypeError) -> HTTPException:
    detail = {"code": error.code, "message": error.message}
    if error.hint:
        detail["hint"] = error.hint
    status = 404 if error.code == "not_found" else 409 if error.code in {"type_key_taken", "builtin_locked"} else 400
    return HTTPException(status_code=status, detail=detail)


@router.get("/node-types")
def list_node_types(kind: str | None = None, include_disabled: bool = False) -> dict:
    return {"items": list_types(kind=kind, include_disabled=include_disabled)}


@router.get("/node-types/palette")
def node_type_palette() -> dict:
    return palette()


@router.get("/node-types/{type_key}")
def node_type_detail(type_key: str) -> dict:
    item = get_type(type_key)
    if item is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"类型不存在：{type_key}"})
    return item


@router.post("/node-types", status_code=201)
def create_node_type(payload: NodeTypeIn) -> dict:
    try:
        return create_type(payload.model_dump())
    except NodeTypeError as error:
        raise _fail(error) from error


@router.patch("/node-types/{type_key}")
def patch_node_type(type_key: str, payload: NodeTypePatch) -> dict:
    changes = {key: value for key, value in payload.model_dump().items() if value is not None}
    if not changes:
        raise HTTPException(status_code=400, detail={"code": "empty", "message": "没有要修改的字段"})
    try:
        return update_type(type_key, changes)
    except NodeTypeError as error:
        raise _fail(error) from error


@router.delete("/node-types/{type_key}", status_code=204)
def remove_node_type(type_key: str) -> None:
    try:
        delete_type(type_key)
    except NodeTypeError as error:
        raise _fail(error) from error
