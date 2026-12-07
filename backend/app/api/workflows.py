"""流程定义 API：列表 / 详情 / 覆盖（版本 +1）/ 预校验。

校验分四层，全部在落库之前完成：
1. 结构：definition 必须有 phases、nodes 两个数组；
2. 节点身份：key 非空且唯一、type 非空；
3. 类型引用：节点带 type_key 时，必须能从 node_types 注册表解析出执行原语且未停用；
4. 依赖图：deps 不得悬空，再用 engine/graph.py 的 compute_waves 做一次环检测。

注意：`resolve_executor()` 自己开 session，而 SQLite 连接池 size=1，事务内再借连接
会自锁，所以校验一律放在 `session_scope()` 之外，读完行先拍成纯 dict 再做校验。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.schemas import WorkflowPut, WorkflowValidateIn
from app.db.base import session_scope
from app.db.models import Workflow, utcnow
from app.engine.graph import GraphError, compute_waves
from app.engine.node_types import NodeTypeError, resolve_executor

router = APIRouter(tags=["workflows"])


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def _err(code: str, message: str, node: str = "") -> dict:
    """统一错误结构：validate 的 errors 项与 PUT 的 detail 是同一个形状。"""
    return {"code": code, "message": message, "node": node}


def _nodes_of(definition: Any) -> list:
    if not isinstance(definition, dict):
        return []
    nodes = definition.get("nodes")
    return nodes if isinstance(nodes, list) else []


def _snapshot(row: Workflow) -> dict:
    """ORM 行 → 纯 dict（在 session 内调用，别把行对象带出 with 块）。"""
    definition = row.definition_json if isinstance(row.definition_json, dict) else {}
    return {
        "id": row.id,
        "name": row.name,
        "template_key": row.template_key,
        "version": int(row.version or 1),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "definition": dict(definition),
    }


def _load(template_key: str) -> dict | None:
    with session_scope() as s:
        row = s.query(Workflow).filter(Workflow.template_key == template_key).one_or_none()
        return _snapshot(row) if row is not None else None


def _not_found(template_key: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "not_found", "message": f"流程不存在：{template_key}"},
    )


def validate_definition(definition: Any) -> list[dict]:
    """纯校验，返回错误列表（空 = 通过）；不写库、不改版本。"""
    if not isinstance(definition, dict):
        return [_err("definition_invalid", "definition 必须是对象")]

    errors: list[dict] = []
    if not isinstance(definition.get("phases"), list):
        errors.append(_err("phases_invalid", "definition.phases 必须是数组"))
    raw_nodes = definition.get("nodes")
    if not isinstance(raw_nodes, list):
        errors.append(_err("nodes_invalid", "definition.nodes 必须是数组"))
        return errors

    keys: list[str] = []
    seen: set[str] = set()
    deps_of: list[tuple[str, Any]] = []
    for index, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            errors.append(_err("node_invalid", f"第 {index + 1} 个节点不是对象"))
            continue
        key = node.get("key")
        if not isinstance(key, str) or not key.strip():
            errors.append(_err("node_key_missing", f"第 {index + 1} 个节点缺少 key"))
            continue
        if key in seen:
            errors.append(_err("node_key_duplicate", f"节点 key 重复：{key}", key))
            continue
        seen.add(key)
        keys.append(key)

        node_type = str(node.get("type") or "").strip()
        type_key = str(node.get("type_key") or "").strip()
        # P1-4：定义只允许写类型键；旧定义只写旧 type 的仍然收（兼容读），两者都没有才报错。
        if not type_key and not node_type:
            errors.append(_err("node_type_missing", "节点缺少 type_key", key))

        if type_key:
            try:
                resolve_executor(type_key)
            except NodeTypeError as error:
                errors.append(_err("node_type_invalid", error.message, key))

        deps_of.append((key, node.get("deps")))

    deps_ok = True
    deps_map: dict[str, list[str]] = {}
    for key, deps in deps_of:
        if deps is None:
            deps_map[key] = []
            continue
        if not isinstance(deps, list):
            errors.append(_err("deps_invalid", "deps 必须是数组", key))
            deps_ok = False
            continue
        missing = [dep for dep in deps if dep not in seen]
        if missing:
            errors.append(
                _err("deps_dangling", f"依赖不存在的节点：{', '.join(map(str, missing))}", key)
            )
            deps_ok = False
        deps_map[key] = [dep for dep in deps if isinstance(dep, str)]

    # 环检测复用 graph.compute_waves：悬空依赖已在上面单独报过，
    # 走到这里还抛 GraphError，原因只可能是成环（消息尾部就是环上的 key）。
    if deps_ok and len(deps_map) == len(keys):
        try:
            compute_waves(deps_map)
        except GraphError as error:
            message = str(error)
            cycle_node = message.rsplit("：", 1)[-1] if "：" in message else ""
            errors.append(_err("graph_cycle", message, cycle_node))
    return errors


@router.get("/workflows")
def list_workflows() -> dict:
    with session_scope() as s:
        rows = s.query(Workflow).order_by(Workflow.id.asc()).all()
        items = [
            {
                "id": row.id,
                "name": row.name,
                "template_key": row.template_key,
                "version": int(row.version or 1),
                "updated_at": _iso(row.updated_at),
                "node_count": len(_nodes_of(row.definition_json)),
            }
            for row in rows
        ]
    return {"items": items}


@router.get("/workflows/{template_key}")
def workflow_detail(template_key: str) -> dict:
    snapshot = _load(template_key)
    if snapshot is None:
        raise _not_found(template_key)
    definition = snapshot["definition"]
    return {
        **snapshot,
        "definition": definition,
        "node_count": len(_nodes_of(definition)),
        "errors": validate_definition(definition),
    }


@router.put("/workflows/{template_key}")
def put_workflow(template_key: str, payload: WorkflowPut) -> dict:
    # 存在性先于校验：key 打错时给 404，而不是拿一条缺 phases 的报文换 400。
    if _load(template_key) is None:
        raise _not_found(template_key)
    errors = validate_definition(payload.definition)
    if errors:
        raise HTTPException(status_code=400, detail=errors[0])

    with session_scope() as s:
        row = s.query(Workflow).filter(Workflow.template_key == template_key).one_or_none()
        if row is None:  # pragma: no cover - 上面刚查过，仅防御并发删除
            raise _not_found(template_key)
        row.definition_json = payload.definition
        if payload.name is not None and payload.name.strip():
            row.name = payload.name.strip()
        row.version = int(row.version or 0) + 1
        row.updated_at = utcnow()
        snapshot = _snapshot(row)

    return {
        **snapshot,
        "node_count": len(_nodes_of(payload.definition)),
        "errors": [],
    }


@router.post("/workflows/{template_key}/validate")
def validate_workflow(template_key: str, payload: WorkflowValidateIn | None = None) -> dict:
    snapshot = _load(template_key)
    if snapshot is None:
        raise _not_found(template_key)
    given = payload.definition if payload is not None else None
    definition = given if given is not None else snapshot["definition"]
    errors = validate_definition(definition)
    return {
        "ok": not errors,
        "errors": errors,
        "template_key": template_key,
        "version": snapshot["version"],
        "node_count": len(_nodes_of(definition)),
    }
