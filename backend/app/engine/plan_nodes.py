"""计划的「节点」层：任务的容器。

形态是三层：``计划 → 节点 → 任务（每任务自带版本历史）``。

- 节点只有「名字 + 类型 + 位置」，不含业务逻辑；``type_key`` 指向 ``node_types``，
  所以节点类型可换、可扩，画布按类型渲染图标与徽标；
- 任务通过 ``plan_tasks.node_uid`` 挂到节点下；
- 老数据没有节点时，按设计章节补建节点并回填，任务一条都不丢。

节点的 ``node_uid`` 只在一份计划内唯一（``N1``、``N2``…），这样它既稳定可读，
又能随计划复制而重置。
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.db.models import PlanNode, PlanTask

# 行为节点的六种 key → 注册表里的默认类型
NODE_TYPE_BY_KEY = {
    "dev": "agent.task",
    "review": "agent.review",
    "test": "verify.command",
    "design": "agent.task",
    "ops": "agent.task",
    "pm": "gate.human",
}

# 章节名常带「2 目录生成」这类序号，建节点名时去掉
_SECTION_INDEX = re.compile(r"^\s*\d+[.、,:：\s]+")


def role_key_for(type_key: str | None) -> str:
    """节点类型 → 角色。计划画布要用它显示「这个位置是谁」而不是「什么类型」。"""
    from app.engine.roles import catalog as role_catalog

    return role_catalog.role_for_type_key(str(type_key or ""))


def clean_name(value: str | None, fallback: str = "未命名节点") -> str:
    text = _SECTION_INDEX.sub("", (value or "").strip())
    return text or fallback


def default_type_for(tasks: list[PlanTask]) -> str:
    """一组任务里出现最多的行为节点 → 注册表类型；没有任务就用 agent.task。"""
    if not tasks:
        return "agent.task"
    tally: dict[str, int] = {}
    for task in tasks:
        tally[task.node_key or "dev"] = tally.get(task.node_key or "dev", 0) + 1
    best = max(tally.items(), key=lambda item: item[1])[0]
    return NODE_TYPE_BY_KEY.get(best, "agent.task")


def next_node_uid(session: Session, plan_id: str) -> str:
    rows = (
        session.query(PlanNode.node_uid).filter(PlanNode.plan_id == plan_id).all()
    )
    used = set()
    for (uid,) in rows:
        match = re.fullmatch(r"N(\d+)", uid or "")
        if match:
            used.add(int(match.group(1)))
    index = 1
    while index in used:
        index += 1
    return f"N{index}"


def ensure_nodes(session: Session, plan_id: str) -> list[PlanNode]:
    """保证每份计划都有节点层；老计划按设计章节建节点并回填任务。

    幂等：已有节点就只补「还没有归属」的任务（按章节找同名节点，找不到就新建）。
    """
    tasks = session.query(PlanTask).filter(PlanTask.plan_id == plan_id).all()

    nodes = session.query(PlanNode).filter(PlanNode.plan_id == plan_id).all()
    if not tasks:
        # 计划还没生成任务时，编译出来的骨架节点照样要能被读到：
        # 画布靠 GET /nodes 渲染，返回空数组等于让人看不见整张图。
        return sorted(nodes, key=lambda node: (node.order_index, node.id or 0))

    by_name = {node.name: node for node in nodes}

    # 按章节分组（None 归「未分组」），保持文档里的出现顺序
    groups: dict[str, list[PlanTask]] = {}
    for task in tasks:
        groups.setdefault(task.design_section or "", []).append(task)

    order = len(nodes)
    for section, members in groups.items():
        # 整章任务都已经挂在某个节点上（按类型成图时是同一个「开发」节点）：
        # 这一章就不能再补一个同名节点，否则每读一次会多出一批没人用的空节点。
        if all(task.node_uid for task in members):
            continue
        name = clean_name(section, "未分组")
        node = by_name.get(name)
        if node is None:
            node = PlanNode(
                plan_id=plan_id,
                node_uid=next_node_uid(session, plan_id),
                name=name,
                type_key=default_type_for(members),
                order_index=order,
            )
            session.add(node)
            session.flush()
            by_name[name] = node
            order += 1
        for task in members:
            if not task.node_uid:
                task.node_uid = node.node_uid
    session.flush()
    return (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan_id)
        .order_by(PlanNode.order_index, PlanNode.id)
        .all()
    )


def role_of(node: PlanNode) -> str:
    """节点的有效角色：显式声明优先，否则跟随 type_key 的默认角色。"""
    explicit = getattr(node, "role_key", None)
    if explicit:
        from app.engine.roles import catalog as role_catalog

        spec = role_catalog.get_role(str(explicit))
        if spec is not None:
            return spec.role_key
    return role_key_for(node.type_key)


def node_dict(node: PlanNode, tasks: list[PlanTask]) -> dict:
    labels = sorted(
        {int(task.version or 1) for task in tasks} or {0}
    )
    latest = max(
        (f"{int(task.major or 1)}.{int(task.minor or 0)}.{int(task.patch or 0)}" for task in tasks),
        default=None,
    )
    return {
        "node_uid": node.node_uid,
        "name": node.name,
        "type_key": node.type_key,
        "role_key": role_of(node),
        "role_explicit": bool(getattr(node, "role_key", None)),
        "description": getattr(node, "description", "") or "",
        "order_index": node.order_index,
        "x": node.x,
        "y": node.y,
        "task_count": len(tasks),
        "task_uids": [task.task_uid for task in tasks],
        "latest_version": latest,
        "latest_version_no": labels[-1] if tasks else 0,
        "created_at": node.created_at.isoformat() if node.created_at else None,
    }


def list_with_tasks(session: Session, plan_id: str) -> list[dict]:
    nodes = ensure_nodes(session, plan_id)
    tasks = session.query(PlanTask).filter(PlanTask.plan_id == plan_id).all()
    grouped: dict[str, list[PlanTask]] = {}
    for task in tasks:
        grouped.setdefault(task.node_uid or "", []).append(task)
    return [node_dict(node, grouped.get(node.node_uid, [])) for node in nodes]


def create_node(
    session: Session,
    plan_id: str,
    *,
    name: str | None = None,
    type_key: str | None = None,
    role_key: str | None = None,
    description: str | None = None,
    x: float | None = None,
    y: float | None = None,
) -> PlanNode:
    count = session.query(PlanNode).filter(PlanNode.plan_id == plan_id).count()
    node = PlanNode(
        plan_id=plan_id,
        node_uid=next_node_uid(session, plan_id),
        name=clean_name(name, f"节点 {count + 1}"),
        type_key=type_key or "agent.task",
        role_key=normalize_role(role_key),
        description=(description or "").strip(),
        order_index=count,
        x=x,
        y=y,
    )
    session.add(node)
    session.flush()
    return node


def normalize_role(value: str | None) -> str | None:
    """把输入的角色名规范化；未知角色返回 None（跟随类型默认），不抛错。"""
    key = str(value or "").strip()
    if not key:
        return None
    from app.engine.roles import catalog as role_catalog

    spec = role_catalog.get_role(key)
    return spec.role_key if spec is not None else None


def update_node(session: Session, node: PlanNode, changes: dict) -> PlanNode:
    if "name" in changes and changes["name"] is not None:
        node.name = clean_name(changes["name"], node.name)
    if changes.get("type_key"):
        node.type_key = changes["type_key"]
    if "role_key" in changes:
        # 显式传空串 = 回到「跟随类型默认」，而不是存一个空角色。
        node.role_key = normalize_role(changes["role_key"])
    if "description" in changes and changes["description"] is not None:
        node.description = str(changes["description"]).strip()
    if changes.get("order_index") is not None:
        node.order_index = int(changes["order_index"])
    if "x" in changes:
        node.x = changes["x"]
    if "y" in changes:
        node.y = changes["y"]
    session.flush()
    return node


def node_tasks(session: Session, plan_id: str, node_uid: str) -> list[PlanTask]:
    return (
        session.query(PlanTask)
        .filter(PlanTask.plan_id == plan_id, PlanTask.node_uid == node_uid)
        .order_by(PlanTask.order_index, PlanTask.id)
        .all()
    )


def get_node(session: Session, plan_id: str, node_uid: str) -> PlanNode | None:
    return (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan_id, PlanNode.node_uid == node_uid)
        .one_or_none()
    )
