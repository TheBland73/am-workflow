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

from app.db.models import Plan, PlanNode, PlanTask
from app.graph import document as graph_doc
from app.graph.document import GraphDocError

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


def next_node_uid(session: Session, plan: Plan | str) -> str:
    """下一个可用编号（``N1``、``N2``…）。编号只在一份计划内唯一。"""
    plan_row = _plan(session, plan)
    return _next_uid(graph_doc.load_document(session, plan_row))


def _plan(session: Session, plan: Plan | str) -> Plan:
    """写点接受「计划对象或计划 id」：老调用方（API、用例）不必为了 id 先查一次。"""
    if isinstance(plan, Plan):
        return plan
    row = session.get(Plan, str(plan))
    if row is None:
        raise GraphDocError(f"计划不存在：{plan}")
    return row


def _next_uid(document: dict) -> str:
    used: set[int] = set()
    for node in document["nodes"]:
        match = re.fullmatch(r"N(\d+)", str(node.get("uid") or ""))
        if match:
            used.add(int(match.group(1)))
    index = 1
    while index in used:
        index += 1
    return f"N{index}"


def _node_row(session: Session, plan_id: str, node_uid: str) -> PlanNode:
    row = (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan_id, PlanNode.node_uid == node_uid)
        .one_or_none()
    )
    if row is None:
        raise GraphDocError(f"节点不存在：{node_uid}")
    return row


def _plan_nodes(session: Session, plan_id: str) -> list[PlanNode]:
    return (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan_id)
        .order_by(PlanNode.order_index, PlanNode.id)
        .all()
    )


def ensure_nodes(session: Session, plan: Plan | str) -> list[PlanNode]:
    """保证每份计划都有节点层；老计划按设计章节建节点并回填任务。

    幂等：已有节点就只补「还没有归属」的任务（按章节找同名节点，找不到就新建）。
    新建走 ``mutate_document``——节点是图的一部分，写它必须经过唯一写入口。
    """
    plan_row = _plan(session, plan)
    plan_id = plan_row.id
    tasks = session.query(PlanTask).filter(PlanTask.plan_id == plan_id).all()
    if not tasks:
        # 计划还没生成任务时，编译出来的骨架节点照样要能被读到：
        # 画布靠 GET /nodes 渲染，返回空数组等于让人看不见整张图。
        return _plan_nodes(session, plan_id)

    document = graph_doc.load_document(session, plan_row)
    by_name = {str(node["name"]): node for node in document["nodes"]}

    # 按章节分组（None 归「未分组」），保持文档里的出现顺序
    groups: dict[str, list[PlanTask]] = {}
    for task in tasks:
        groups.setdefault(task.design_section or "", []).append(task)

    born = False
    order = len(document["nodes"])
    for section, members in groups.items():
        # 整章任务都已经挂在某个节点上（按类型成图时是同一个「开发」节点）：
        # 这一章就不能再补一个同名节点，否则每读一次会多出一批没人用的空节点。
        if all(task.node_uid for task in members):
            continue
        name = clean_name(section, "未分组")
        node = by_name.get(name)
        if node is None:
            node = {
                "uid": _next_uid(document),
                "name": name,
                "type_key": default_type_for(members),
                "role_key": "",
                "description": "",
                "order_index": order,
            }
            document["nodes"].append(node)
            by_name[name] = node
            born = True
            order += 1
        for task in members:
            if not task.node_uid:
                task.node_uid = str(node["uid"])
    if born:
        graph_doc.save_document(session, plan_row, document)
    session.flush()
    return _plan_nodes(session, plan_id)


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
    plan: Plan | str,
    *,
    name: str | None = None,
    type_key: str | None = None,
    role_key: str | None = None,
    description: str | None = None,
    x: float | None = None,
    y: float | None = None,
) -> PlanNode:
    """加一个节点：改真相，物化投影，再把物化出来的那一行交回去。"""
    plan_row = _plan(session, plan)
    created: dict[str, str] = {}

    def change(document: dict) -> None:
        uid = _next_uid(document)
        created["uid"] = uid
        document["nodes"].append(
            {
                "uid": uid,
                "name": clean_name(name, f"节点 {len(document['nodes']) + 1}"),
                "type_key": type_key or "agent.task",
                "role_key": normalize_role(role_key) or "",
                "description": (description or "").strip(),
                "order_index": len(document["nodes"]),
            }
        )
        if x is not None and y is not None:
            document["layout"][uid] = [float(x), float(y)]

    graph_doc.mutate_document(session, plan_row, change)
    return _node_row(session, plan_row.id, created["uid"])


def normalize_role(value: str | None) -> str | None:
    """把输入的角色名规范化；未知角色返回 None（跟随类型默认），不抛错。"""
    key = str(value or "").strip()
    if not key:
        return None
    from app.engine.roles import catalog as role_catalog

    spec = role_catalog.get_role(key)
    return spec.role_key if spec is not None else None


def update_node(
    session: Session, plan: Plan | str, node: PlanNode | str, changes: dict
) -> PlanNode:
    """改节点：同样只改真相。``node`` 可以是行，也可以是 ``node_uid``。"""
    plan_row = _plan(session, plan)
    uid = node.node_uid if isinstance(node, PlanNode) else str(node)

    def change(document: dict) -> None:
        target = next(
            (item for item in document["nodes"] if item["uid"] == uid), None
        )
        if target is None:
            raise GraphDocError(f"节点不存在：{uid}")
        if "name" in changes and changes["name"] is not None:
            target["name"] = clean_name(changes["name"], target["name"])
        if changes.get("type_key"):
            target["type_key"] = str(changes["type_key"])
        if "role_key" in changes:
            # 显式传空串 = 回到「跟随类型默认」，而不是存一个空角色。
            target["role_key"] = normalize_role(changes["role_key"]) or ""
        if "description" in changes and changes["description"] is not None:
            target["description"] = str(changes["description"]).strip()
        if changes.get("order_index") is not None:
            target["order_index"] = int(changes["order_index"])
        if "x" in changes or "y" in changes:
            point = list(document["layout"].get(uid) or [0.0, 0.0])
            point[0] = changes.get("x", point[0])
            point[1] = changes.get("y", point[1])
            if point[0] is None or point[1] is None:
                document["layout"].pop(uid, None)
            else:
                document["layout"][uid] = [float(point[0]), float(point[1])]

    graph_doc.mutate_document(session, plan_row, change)
    return _node_row(session, plan_row.id, uid)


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
