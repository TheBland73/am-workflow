"""角色挂载层：节点 ↔ 任务集。

这一层回答三个问题：

1. **这个节点是哪个角色**（``resolve_role``）——显式 ``config.role_key`` 优先，
   其次按 ``type_key``，最后按旧 ``type`` 兜底；
2. **它挂了哪些任务**（``mounted_tasks``）——运行期是 ``Task``，计划期是 ``PlanTask``；
3. **挂得对不对**（``build_slots`` / ``validate``）——按角色的 ``task_slots`` 归位，
   缺必需槽、挂到不许挂的角色、一槽多任务都算问题，严重度由 ``mount_policy`` 决定。

关键判断：**任务集是角色的输入，不是角色的实现**。同一个 ``gate`` 角色，今天挂
"跑单测"的任务，明天挂"跑契约测试"的任务，角色的判定逻辑一点不变。反过来，如果
把验证命令写死在节点里，节点就退化成了"任务编码"，画布再也复用不了。
"""

from __future__ import annotations

from typing import Any

from app.engine.roles import catalog
from app.engine.roles.spec import RoleContext, RoleError, RoleSpec, TaskSlot

# 槽位归位时，"没声明 role_keys"的槽是兜底槽；同一个角色最多一个兜底槽。
FALLBACK_SLOT = "tasks"


def resolve_role(ctx: Any) -> RoleSpec:
    """解析节点角色。显式配置优先，绝不"猜"成别的角色。"""
    config = dict(getattr(ctx, "config", None) or {})
    explicit = config.get("role_key") or config.get("role") or ""
    if explicit:
        spec = catalog.get_role(str(explicit))
        if spec is None:
            raise RoleError(
                f"未知角色 {explicit}",
                hint="可用角色见 /api/roles，或写 type_key 由类型推断",
            )
        return spec
    type_key = str(getattr(ctx, "type_key", "") or config.get("type_key") or "")
    if type_key:
        return catalog.ROLES[catalog.role_for_type_key(type_key)]
    legacy = str(getattr(ctx, "type", "") or "")
    return catalog.ROLES[catalog.role_for_legacy(legacy)]


def mounted_tasks(run_id: str, node_key: str) -> list[dict]:
    """运行期：这个节点挂载的任务（``Task.node_key`` 指向节点）。"""
    from app.engine.roles import support

    return [row for row in support.task_rows(run_id) if str(row.get("node_key") or "") == node_key]


def run_tasks(run_id: str) -> list[dict]:
    """运行期：整轮运行的任务集（``task_scope="run"`` 的判定角色用）。"""
    from app.engine.roles import support

    return support.task_rows(run_id)


def planned_tasks(plan_id: str, node_uid: str) -> list[dict]:
    """计划期：这个节点在计划里挂载的任务（编排前预览用）。"""
    from app.engine.roles import support

    return support.plan_tasks_for_node(plan_id, node_uid)


def _slot_for(spec: RoleSpec, task: dict) -> TaskSlot | None:
    role_key = str(task.get("role_key") or task.get("assignee_role") or "").strip().lower()
    for slot in spec.task_slots:
        if role_key and role_key in tuple(r.lower() for r in slot.role_keys):
            return slot
    for slot in spec.task_slots:
        if not slot.role_keys:
            return slot
    return None


def build_slots(spec: RoleSpec, tasks: list[dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """按角色声明把任务归位，同时产出挂载问题清单。"""
    slots: dict[str, list[dict]] = {slot.slot_key: [] for slot in spec.task_slots}
    issues: list[dict] = []

    if spec.mount_policy == "forbidden" and tasks:
        issues.append({
            "code": "mount_forbidden",
            "severity": "blocking",
            "message": f"角色 {spec.name}（{spec.role_key}）不挂任务，但这里挂了 {len(tasks)} 个",
            "tasks": [str(t.get("task_uid")) for t in tasks][:20],
        })
        slots.setdefault(FALLBACK_SLOT, []).extend(tasks)
        return slots, issues

    for task in tasks:
        slot = _slot_for(spec, task)
        if slot is None:
            slots.setdefault(FALLBACK_SLOT, []).append(task)
            issues.append({
                "code": "slot_unmatched",
                "severity": "warning" if spec.mount_policy != "strict" else "blocking",
                "message": (
                    f"任务 {task.get('task_uid')}（role={task.get('role_key')}）"
                    f"对不上角色 {spec.name} 的任何任务槽"
                ),
                "task_uid": str(task.get("task_uid")),
            })
            continue
        slots[slot.slot_key].append(task)

    for slot in spec.task_slots:
        rows = slots.get(slot.slot_key) or []
        if slot.required and not rows:
            issues.append({
                "code": "slot_empty",
                "severity": "blocking",
                "message": f"角色 {spec.name} 的必需任务槽「{slot.label}」是空的",
                "slot_key": slot.slot_key,
            })
        if not slot.multiple and len(rows) > 1:
            issues.append({
                "code": "slot_multi",
                "severity": "blocking",
                "message": f"任务槽「{slot.label}」只允许一个任务，实际 {len(rows)} 个",
                "slot_key": slot.slot_key,
            })
    return slots, issues


def blocking_issues(issues: list[dict]) -> list[dict]:
    return [item for item in issues if item.get("severity") == "blocking"]


def enforce(spec: RoleSpec, issues: list[dict]) -> None:
    """按挂载策略决定是否拒绝启动。

    ``strict`` 拒绝启动：配置错了必须当场暴露，不能跑到一半才说"没任务可验"。
    ``advisory`` 只记警告：允许"先摆位置、任务后补"的过渡态。
    """
    if spec.mount_policy != "strict":
        return
    blocking = blocking_issues(issues)
    if not blocking:
        return
    detail = "；".join(item["message"] for item in blocking[:4])
    raise RoleError(f"节点挂载不合法：{detail}", role_key=spec.role_key,
                    hint="补齐任务槽，或把节点角色改成允许空挂载的角色")


def task_set_view(spec: RoleSpec, tasks: list[dict], issues: list[dict]) -> dict[str, Any]:
    """给 API/前端看的任务集视图：角色、槽位、任务、问题。"""
    slots, _ = build_slots(spec, tasks)
    return {
        "role": spec.to_dict(),
        "task_count": len(tasks),
        "tasks": tasks,
        "slots": [
            {
                "slot": slot.to_dict(),
                "tasks": slots.get(slot.slot_key) or [],
                "filled": bool(slots.get(slot.slot_key)),
            }
            for slot in spec.task_slots
        ],
        "unassigned": slots.get(FALLBACK_SLOT) or [],
        "issues": issues,
        "blocking": len(blocking_issues(issues)),
        "mount_policy": spec.mount_policy,
    }


def build_context(ctx: Any, spec: RoleSpec,
                  tasks: list[dict] | None = None) -> RoleContext:
    if tasks is not None:
        rows = tasks
    elif spec.task_scope == "run":
        rows = run_tasks(ctx.run_id)
    else:
        rows = mounted_tasks(ctx.run_id, ctx.node_key)
    if spec.task_scope == "run":
        # 判定角色按工件审全量任务：节点上没挂任务是正常的，不做槽装配校验。
        # 强行要求"必需槽必须有人"只会把合法的判定节点拦在启动前（trace_check 事故）。
        return RoleContext(spec=spec, node=ctx, tasks=rows, slots={}, mount_issues=[])
    slots, issues = build_slots(spec, rows)
    return RoleContext(spec=spec, node=ctx, tasks=rows, slots=slots, mount_issues=issues)


def plan_task_set(plan_id: str, node_uid: str, role_key: str = "") -> dict[str, Any]:
    """计划期视图：编排之前就能看到"这个节点将来会挂哪些任务"。

    角色解析顺序与运行期一致：显式 role_key 参数 → 节点自身声明 → type_key 默认。
    """
    from app.db.base import session_scope
    from app.engine import plan_nodes

    spec = catalog.get_role(role_key) if role_key else None
    node_role = ""
    with session_scope() as s:
        row = plan_nodes.get_node(s, plan_id, node_uid)
        if row is None:
            raise RoleError(f"节点不存在：{node_uid}", role_key=role_key)
        node_role = plan_nodes.role_of(row)
        type_key = str(row.type_key or "")
    if spec is None:
        spec = catalog.ROLES[node_role or catalog.role_for_type_key(type_key)]
    tasks = planned_tasks(plan_id, node_uid)
    if spec.task_scope == "run":
        # 判定角色不装配任务，计划期也不该报"必需槽为空"
        view = task_set_view(spec, tasks, [])
    else:
        _slots, issues = build_slots(spec, tasks)
        view = task_set_view(spec, tasks, issues)
    view["plan_id"] = plan_id
    view["node_uid"] = node_uid
    view["node_role"] = node_role
    return view
