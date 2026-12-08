"""节点与任务状态改写。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_failures import (
    NODE_PATCH_STATUSES,
    TASK_PATCH_STATUSES,
    _fail,
    _notice,
)


async def state_patch_handler(rc: RoleContext) -> RoleResult:
    """受控状态修补：只改节点/任务状态，白名单之外一律拒绝并记账。

    为什么不给"改成 done"的口子：状态是判定的产物，能直接改状态就等于绕过了所有门。
    本角色只允许把东西**退回去**（pending / skipped），不允许把没跑过的东西标成跑过。
    """
    patch = rc.cfg("patch")
    source = "config"
    if not isinstance(patch, dict) or not patch:
        evidence_name = str(rc.cfg("patch_evidence") or f"state-patch-{rc.node_key}")
        loaded = support.load_evidence(rc.run_id, evidence_name)
        if isinstance(loaded, dict) and loaded:
            patch = loaded
            source = evidence_name
    if not isinstance(patch, dict) or not patch:
        return _fail("缺少 patch 配置（cfg.patch 或 patch-evidence 证据文件）",
                     details={"patch_source": source})

    reason = str(rc.cfg("reason") or rc.feedback or "").strip()
    if not reason:
        return _fail("改状态必须写原因", details={"patch_source": source,
                                              "patch": sorted(patch)})

    node_items: dict[str, Any] = {}
    nodes_block = patch.get("nodes")
    if isinstance(nodes_block, dict):
        node_items.update({str(key): value for key, value in nodes_block.items()})
    for key, value in patch.items():
        if key in ("nodes", "tasks", "reason", "note", "comment"):
            continue
        if isinstance(value, str):
            node_items.setdefault(str(key), value)
    task_items: dict[str, Any] = {}
    tasks_block = patch.get("tasks")
    if isinstance(tasks_block, dict):
        task_items.update({str(key): value for key, value in tasks_block.items()})

    if not node_items and not task_items:
        return _fail("patch 里没有可执行的条目", details={"patch_source": source,
                                                     "patch": sorted(patch)})

    applied: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    before: dict[str, str] = {}
    after: dict[str, str] = {}

    for key, raw_status in node_items.items():
        status = str(raw_status or "").strip()
        row = support.node_by_key(rc.run_id, key)
        if row is None:
            rejected.append({"kind": "node", "target": key, "status": status,
                             "reason": "节点不存在"})
            continue
        if status not in NODE_PATCH_STATUSES:
            rejected.append({"kind": "node", "target": key, "status": status,
                             "reason": "节点状态白名单只允许 " + " / ".join(NODE_PATCH_STATUSES)})
            continue
        current = str(row.get("status") or "")
        before[f"node:{key}"] = current
        support.set_node_status(int(row["id"]), status)
        after[f"node:{key}"] = status
        applied.append({"kind": "node", "target": key, "from": current, "to": status})

    for key, raw_status in task_items.items():
        status = str(raw_status or "").strip()
        row = support.task_row(rc.run_id, key)
        if row is None:
            rejected.append({"kind": "task", "target": key, "status": status,
                             "reason": "任务不存在"})
            continue
        if status not in TASK_PATCH_STATUSES:
            rejected.append({"kind": "task", "target": key, "status": status,
                             "reason": "任务状态白名单只允许 " + " / ".join(TASK_PATCH_STATUSES)})
            continue
        current = str(row.get("status") or "")
        before[f"task:{key}"] = current
        if not support.set_task_status(rc.run_id, key, status):
            rejected.append({"kind": "task", "target": key, "status": status,
                             "reason": "写入失败"})
            continue
        after[f"task:{key}"] = status
        applied.append({"kind": "task", "target": key, "from": current, "to": status})

    evidences = {
        "applied": applied,
        "rejected": rejected,
        "patch_source": source,
        "before": before,
        "after": after,
    }
    metrics = {"applied_count": len(applied), "rejected_count": len(rejected)}
    details = {
        "patch_source": source,
        "reason": reason,
        "before": before,
        "after": after,
        "rejected": rejected,
    }

    if not applied:
        await _notice(rc, "error", f"状态修补全部被拒绝（{len(rejected)} 条）",
                      rejected=rejected[:10])
        return _fail(
            f"状态修补全部被拒绝（{len(rejected)} 条），未改动任何状态",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(rejected),
        )

    if rejected:
        await _notice(rc, "warn", f"状态修补 {len(applied)} 条生效，{len(rejected)} 条被拒绝",
                      rejected=rejected[:10])
    else:
        await _notice(rc, "info", f"状态修补 {len(applied)} 条生效", reason=reason)
    return RoleResult(
        verdict="pass",
        summary=(
            f"已修补 {len(applied)} 条状态"
            + (f"，拒绝 {len(rejected)} 条" if rejected else "")
            + f"；原因：{reason[:60]}"
        ),
        evidences=evidences, metrics=metrics, details=details,
    )
