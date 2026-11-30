"""节点角色 API。

角色是「位置」，不是「任务」：任务是挂在角色上的集合。这组接口回答三件事——

- GET   /roles                            角色目录（按家族分组 + 判据形态）
- GET   /roles/{role_key}                 单个角色的行为契约
- GET   /runs/{run_id}/roles/{node_key}   节点当前角色 + 已挂任务集 + 挂载问题
- PATCH /runs/{run_id}/roles/{node_key}   就地换角色（不换类型、不动端口）
- GET   /plans/{plan_id}/roles/{node_uid} 计划期预览：编排前这个节点未来会挂哪些任务

挂载问题分 blocking 与非 blocking：只有 ``mount_policy=strict`` 的角色会在执行前被拦，
其余角色把问题写进证据照常跑——「报」与「拦」是两件事，接口必须都暴露出来。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.schemas import RoleChangeIn
from app.db.base import session_scope
from app.db.models import Node
from app.engine.roles import catalog as role_catalog
from app.engine.roles import mounts, support
from app.engine.roles.spec import RoleError

router = APIRouter(tags=["roles"])


class _NodeView:
    """把 Node 行包成 resolve_role 认识的形状（它只读 config / type_key / type）。"""

    def __init__(self, row: dict) -> None:
        self.row = row
        self.config = dict(row.get("config_json") or {})
        self.type_key = str(self.config.get("type_key") or "")
        self.type = str(row.get("type") or "")
        self.run_id = str(row.get("run_id") or "")
        self.node_key = str(row.get("node_key") or "")


def _row(run_id: str, node_key: str) -> dict:
    row = support.node_by_key(run_id, node_key)
    if row is None:
        raise HTTPException(404, f"节点不存在：{run_id}/{node_key}")
    return row


def _view(run_id: str, node_key: str) -> dict:
    row = _row(run_id, node_key)
    view = _NodeView(row)
    try:
        spec = mounts.resolve_role(view)
    except RoleError as error:
        raise HTTPException(400, error.message) from error
    tasks = mounts.mounted_tasks(run_id, node_key)
    _, issues = mounts.build_slots(spec, tasks)
    payload = mounts.task_set_view(spec, tasks, issues)
    payload.update({
        "run_id": run_id,
        "node_key": node_key,
        "name": row.get("name"),
        "node_type": row.get("type"),
        "type_key": view.type_key,
        "phase": row.get("phase"),
        "status": row.get("status"),
    })
    return payload


@router.get("/roles")
def list_roles() -> dict:
    return role_catalog.catalog_payload()


@router.get("/roles/{role_key}")
def role_detail(role_key: str) -> dict:
    spec = role_catalog.get_role(role_key)
    if spec is None:
        raise HTTPException(404, f"未知角色：{role_key}")
    return spec.to_dict()


@router.get("/runs/{run_id}/roles/{node_key}")
def node_role_view(run_id: str, node_key: str) -> dict:
    return _view(run_id, node_key)


@router.patch("/runs/{run_id}/roles/{node_key}")
def switch_node_role(run_id: str, node_key: str, payload: RoleChangeIn) -> dict:
    spec = role_catalog.get_role(payload.role_key)
    if spec is None:
        raise HTTPException(400, f"未知角色：{payload.role_key}")
    with session_scope() as s:
        node = (
            s.query(Node)
            .filter(Node.run_id == run_id, Node.node_key == node_key)
            .one_or_none()
        )
        if node is None:
            raise HTTPException(404, f"节点不存在：{run_id}/{node_key}")
        if node.status == "running":
            raise HTTPException(400, "节点正在运行，不能换角色")
        config = dict(node.config_json or {})
        config["role_key"] = spec.role_key
        node.config_json = config
    return _view(run_id, node_key)


@router.get("/plans/{plan_id}/roles/{node_uid}")
def plan_role_view(plan_id: str, node_uid: str, role_key: str = "") -> dict:
    """编排之前先看：这个节点的角色会要求哪些任务槽。"""
    try:
        return mounts.plan_task_set(plan_id, node_uid, role_key)
    except RoleError as error:
        raise HTTPException(400, error.message) from error
