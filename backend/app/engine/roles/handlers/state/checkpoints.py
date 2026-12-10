"""检查点写入、查找与恢复。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

from .role_failures import (
    PRE_RESTORE_PREFIX,
    _as_list,
    _dedupe,
    _fail,
    _notice,
)


def _checkpoint_name(value: Any) -> str:
    """检查点标识归一：允许传文件名，也允许传 ``evidence/checkpoints/xxx.json``。"""
    text = str(value or "").strip().replace("\\", "/").rstrip("/")
    if not text:
        return ""
    return text.split("/")[-1]

def _save_checkpoint(run_id: str, label: str, snapshot: dict[str, Any],
                     node_key: str) -> tuple[str, str]:
    """写检查点，返回 ``(文件名, 相对路径)``。

    ``support.save_checkpoint`` 的现行签名不带 ``node_key``，但角色层希望把归属也写进去；
    这里先按带 ``node_key`` 的方式调用，签名对不上（TypeError 在入参绑定阶段就抛出，
    此时还没有落盘）再退回三参数调用，保证两种 support 版本都能用。
    """
    try:
        raw = support.save_checkpoint(run_id, label, snapshot, node_key=node_key)
    except TypeError:
        raw = support.save_checkpoint(run_id, label, snapshot)
    if isinstance(raw, dict):  # 将来若改成返回结构化对象也能吃下
        raw = raw.get("path") or raw.get("id") or ""
    path = str(raw or "")
    name = _checkpoint_name(path)
    if not name:  # 兜底：至少让 load_checkpoint 能按 label 找回
        raise RoleError("检查点写入后没有返回有效标识")
    return name, path

def _find_checkpoint(run_id: str, label: str) -> dict | None:
    """按标签找最近一条检查点索引（同标签重复拍时取最新那条）。"""
    if not label:
        return None
    for item in reversed(support.list_checkpoints(run_id)):
        if str(item.get("label") or "") == label:
            return item
    return None

def _load_snapshot(run_id: str, name: str) -> dict | None:
    """按文件名读快照正文；索引里没有或读坏了都当"不可用"。"""
    name = _checkpoint_name(name)
    if not name:
        return None
    return support.load_checkpoint(run_id, name)

def _latest_foreign_checkpoint(rc: RoleContext) -> tuple[str, dict | None]:
    """取"最近一个不是本节点拍的"检查点：本节点自己拍的快照不能用来回滚自己。"""
    for item in reversed(support.list_checkpoints(rc.run_id)):
        name = str(item.get("name") or "")
        if not name:
            continue
        if str(item.get("label") or "") == f"{rc.node_key}@{rc.attempt_no}":
            continue
        snapshot = support.load_checkpoint(rc.run_id, name)
        if not snapshot:
            continue
        if _origin_of(rc.run_id, snapshot) == rc.node_key:
            continue
        return name, snapshot
    return "", None

def _origin_of(run_id: str, snapshot: dict) -> str:
    """从快照标签里认出"这是谁拍的"：标签形如 ``node_key@attempt``。

    只认真正存在于本 run 的节点 key，避免把 ``pre-restore-dev`` 这类标签当成节点。
    """
    label = str((snapshot or {}).get("label") or "").strip()
    candidates: list[str] = []
    if "@" in label:
        candidates.append(label.split("@", 1)[0].strip())
    candidates.append(label)
    for key in candidates:
        if key and support.node_by_key(run_id, key) is not None:
            return key
    return ""

async def checkpoint_handler(rc: RoleContext) -> RoleResult:
    """拍一份可回放的运行快照。

    **幂等键 = (run_id, node_key, attempt_no)**，落成标签 ``"{node_key}@{attempt_no}"``：
    同一位置第 N 次尝试重复进入时，先按标签查索引，命中即复用已落盘的快照，不再写第二份；
    这样重试不会把检查点目录灌满，也不会让"回滚到哪一个"变得含糊。
    """
    label = str(rc.cfg("label") or f"{rc.node_key}@{rc.attempt_no}")
    try:
        existing = _find_checkpoint(rc.run_id, label)
        snapshot: dict[str, Any] | None = None
        name = ""
        path = ""
        reused = False
        if existing is not None:
            name = str(existing.get("name") or "")
            snapshot = _load_snapshot(rc.run_id, name)
            if snapshot is not None:
                reused = True
                path = f"evidence/checkpoints/{name}"
            else:  # 索引在、文件没了：当没拍过，重新落一份
                existing = None
        if snapshot is None:
            # 先提交工作区再拍快照：git_head 才能与这份快照对应。
            support.commit_workspace_checkpoint(rc.run_id, label=label, node_key=rc.node_key)
            snapshot = support.snapshot_state(rc.run_id, label=label)
            name, path = _save_checkpoint(rc.run_id, label, snapshot, rc.node_key)
    except Exception as exc:  # 快照失败不能穿透成 NodeFailureError 之外的异常
        await _notice(rc, "error", f"检查点写入失败：{exc}", label=label)
        return _fail(f"检查点写入失败：{exc}", details={"label": label, "error": str(exc)})

    nodes = list(snapshot.get("nodes") or [])
    tasks = list(snapshot.get("tasks") or [])
    versions = dict(snapshot.get("artifacts") or {})
    evidences = {
        "checkpoint_id": name,
        "label": label,
        "artifact_versions": versions,
        "fingerprint": snapshot.get("fingerprint"),
        "created_at": snapshot.get("created_at"),
        "reused": reused,
    }
    metrics = {"node_count": len(nodes), "task_count": len(tasks)}
    details = {
        "path": path,
        "reused": reused,
        "scope": str(rc.cfg("scope", "tasks")),
        "artifact_kinds": sorted(versions),
    }
    if reused:
        await _notice(rc, "info", f"检查点已存在，复用 {name}", label=label)
        return RoleResult(
            verdict="pass",
            summary=f"检查点 {label} 已存在，复用已有快照（幂等）",
            evidences=evidences, metrics=metrics, details=details,
        )
    await _notice(rc, "info", f"已拍检查点 {label}", checkpoint=name)
    return RoleResult(
        verdict="pass",
        summary=f"已拍检查点 {label}：{len(nodes)} 个节点、{len(tasks)} 个任务",
        evidences=evidences, metrics=metrics, details=details,
    )

async def restore_handler(rc: RoleContext) -> RoleResult:
    """退回到某个检查点，作废其下游，从那里继续跑。

    **裸恢复可回退的保证**：动手之前先给自己拍一张 ``pre-restore-{node_key}`` 快照并落盘，
    然后才 ``apply_snapshot`` + ``invalidate_downstream``。即使调用方没写 ``confirm``，
    因为这张"后悔药"快照已经在盘上，这次恢复本身仍然可以被下一次恢复撤销——
    所以照常执行，只把这件事记进 ``details["note"]``。
    """
    # 1) 选快照：显式 id → 显式 label → 最近一个非本节点拍的
    source = ""
    snapshot: dict[str, Any] | None = None
    checkpoint_id = _checkpoint_name(rc.cfg("checkpoint_id") or rc.cfg("checkpoint"))
    label = str(rc.cfg("label") or "")
    if checkpoint_id:
        snapshot = _load_snapshot(rc.run_id, checkpoint_id)
        source = checkpoint_id
        if snapshot is None:
            return _fail(f"检查点 {checkpoint_id} 不存在或已损坏，无法恢复",
                         details={"checkpoint_id": checkpoint_id})
    elif label:
        item = _find_checkpoint(rc.run_id, label)
        if item is not None:
            source = str(item.get("name") or "")
            snapshot = _load_snapshot(rc.run_id, source)
        if snapshot is None:
            return _fail(f"标签为 {label} 的检查点不存在，无法恢复", details={"label": label})
    else:
        source, snapshot = _latest_foreign_checkpoint(rc)
        if snapshot is None:
            return _fail("没有可用检查点，无法恢复", details={"scope": "latest-foreign"})

    # 2) 先记当前状态（这张快照是"裸恢复可回退"的唯一凭据）
    pre_label = f"{PRE_RESTORE_PREFIX}{rc.node_key}@{rc.attempt_no}"
    try:
        # 后悔药也钉一次工作区提交：恢复失败时至少能回到动手前。
        support.commit_workspace_checkpoint(rc.run_id, label=pre_label, node_key=rc.node_key)
        pre_snapshot = support.snapshot_state(rc.run_id, label=pre_label)
        pre_name, pre_path = _save_checkpoint(rc.run_id, pre_label, pre_snapshot, rc.node_key)
    except Exception as exc:
        # 没有后悔药就不动手：这一步失败必须是 fail，绝不能继续恢复
        await _notice(rc, "error", f"pre-restore 快照写入失败，放弃恢复：{exc}")
        return _fail(f"恢复前无法记录当前状态，已放弃恢复：{exc}",
                     details={"restored_from": source, "error": str(exc)})
    pre_verified = _find_checkpoint(rc.run_id, pre_label) is not None

    # 3) 应用快照 + 作废下游
    scope = str(rc.cfg("scope", "tasks"))
    origin = str(rc.cfg("from_node") or _origin_of(rc.run_id, snapshot) or "")
    applied: dict[str, Any] = {}
    invalidated: list[str] = []
    try:
        applied = support.apply_snapshot(rc.run_id, snapshot, scope=scope)
    except Exception as exc:
        await _notice(rc, "error", f"快照应用失败：{exc}", restored_from=source)
        return _fail(f"快照应用失败：{exc}",
                     details={"restored_from": source, "pre_restore_id": pre_name})
    anchor_error = ""
    if origin:
        try:
            invalidated = list(support.invalidate_downstream(
                rc.run_id, origin, include_self=False
            ))
        except Exception as exc:  # 锚点不存在/越界：状态已经复位，但下游没作废，必须暴露
            anchor_error = str(exc)
    if anchor_error:
        await _notice(rc, "error", f"下游作废失败：{anchor_error}", from_node=origin)
        return _fail(
            f"状态已按 {source} 复位，但下游作废失败：{anchor_error}",
            blocking=1,
            evidences={"restored_from": source, "pre_restore_id": pre_name,
                       "invalidated_nodes": []},
            details={"from_node": origin, "applied": applied, "pre_restore_path": pre_path},
        )

    # 4) 记账：谁被作废，谁提供后悔药
    confirmed = bool(rc.cfg("confirm", False))
    require_confirm = bool(rc.cfg("require_confirm", True))
    details: dict[str, Any] = {
        "from_node": origin,
        "scope": scope,
        "applied": applied,
        "pre_restore_path": pre_path,
        "pre_restore_verified": pre_verified,
        "confirm": confirmed,
    }
    if not confirmed and require_confirm:
        details["note"] = "已验证 pre-restore 快照存在，裸恢复可回退"
    if not origin:
        details["note"] = (
            str(details.get("note", "")) + "；快照未记录来源节点，本次未作废下游"
        ).lstrip("；")
        await _notice(rc, "warn", f"检查点 {source} 没有来源节点记录，未作废下游")

    evidences = {
        "restored_from": source,
        "pre_restore_id": pre_name,
        "invalidated_nodes": invalidated,
        "fingerprint": (snapshot or {}).get("fingerprint"),
        "checkpoint_created_at": (snapshot or {}).get("created_at"),
    }
    metrics = {"invalidated_count": len(invalidated)}
    await _notice(rc, "warn", f"已回退到 {source}，作废 {len(invalidated)} 个下游节点",
                  restored_from=source, invalidated=invalidated[:20])
    return RoleResult(
        verdict="pass",
        summary=f"已回退到检查点 {source}，作废 {len(invalidated)} 个下游节点",
        restore_to=origin or None,
        evidences=evidences, metrics=metrics, details=details,
    )

async def restore_dev_handler(rc: RoleContext) -> RoleResult:
    """把问题直达负责人：只把指定任务退回 pending，不回滚图状态。

    与 ``restore`` 的边界：
    - ``restore`` 改的是**图**（节点状态按快照复位 + 下游作废），代价大、影响面宽；
    - ``restore_dev`` 改的是**任务**（指定任务 + 其一层下游任务回 pending），
      节点留在原地，跑完立刻能继续，不需要重放整条链。

    只下探一层是有意的：再往下就是"整体重跑"，那正是本角色要避免的事。
    """
    targets = _dedupe(_as_list(rc.cfg("task_uid")) + _as_list(rc.cfg("targets")))
    if not targets:
        # 没显式点名就用挂载的任务槽：先找修复槽，再找实现槽，最后兜底全部挂载任务
        for slot_key in ("fix", "impl"):
            targets = _dedupe(rc.task_uids(slot_key))
            if targets:
                break
        if not targets:
            targets = _dedupe(rc.task_uids())
    if not targets:
        return _fail("没有指定要返工的任务", details={"slots": sorted(rc.slots)})

    rows = {str(row.get("task_uid")): row for row in support.task_rows(rc.run_id)}
    reworked: list[str] = []
    cascaded: list[dict[str, str]] = []
    missing: list[str] = []
    for uid in targets:
        if support.set_task_status(rc.run_id, uid, "pending"):
            reworked.append(uid)
        else:
            missing.append(uid)

    if not reworked:
        return _fail(f"返工目标都不存在：{', '.join(missing[:8])}",
                     details={"targets": targets, "missing": missing})

    seen = set(reworked)
    for uid in reworked:
        for other_uid, row in rows.items():
            if other_uid in seen:
                continue
            deps = [str(dep) for dep in (row.get("deps_json") or [])]
            if uid not in deps:
                continue
            if support.set_task_status(rc.run_id, other_uid, "pending"):
                cascaded.append({"task_uid": other_uid, "depended_on": uid})
                seen.add(other_uid)

    reason = str(rc.cfg("reason") or rc.feedback or "").strip()
    cascaded_uids = [item["task_uid"] for item in cascaded]
    evidences = {
        "reworked_tasks": reworked,
        "cascaded": cascaded_uids,
        "reason": reason,
        "missing": missing,
    }
    details = {
        "cascaded": cascaded,
        "reason": reason,
        "missing": missing,
    }
    metrics = {"reworked_count": len(reworked), "cascaded_count": len(cascaded)}
    await _notice(rc, "warn",
                  f"返工目标 {len(reworked)} 个，连带 {len(cascaded)} 个下游任务回 pending",
                  targets=reworked[:20])
    return RoleResult(
        verdict="rework",
        summary=(
            f"已把 {len(reworked)} 个任务退回 pending"
            + (f"，连带 {len(cascaded)} 个下游任务" if cascaded else "")
            + ("（未写原因）" if not reason else "")
        ),
        targets=reworked,
        evidences=evidences, metrics=metrics, details=details,
    )
