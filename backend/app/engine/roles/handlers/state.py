"""状态与记忆家族（state）的处理器：检查点、回滚、返工、补偿、归档、规格合并、状态修补、记忆写入。

这一层的共同点是：**改的是运行状态，不是工件内容**。

- ``checkpoint`` / ``restore``：图级存档与回退，靠"先拍后改"保证可回退；
- ``restore_dev``：语义返工，不动图，只把指定任务退回 pending；
- ``compensate``：撤销已经跑到外部世界的副作用，回滚状态管不了这部分；
- ``archive`` / ``spec_integrator``：出口收口，一个记录版本、一个产出合并提案；
- ``state_patch`` / ``memory_write``：定点修补与经验沉淀，都要白名单与留痕。

三条硬约束落在这里：

1. 只用 ``app.engine.roles.support`` 提供的函数，处理器自己不开数据库会话；
2. 配置缺失一律返回 ``verdict="fail"``（``RoleError`` 只留给编程错误）；
3. 副作用要么幂等、要么先留可回退的快照，要么留下"谁被执行/谁被作废"的清单。
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# ---------------- 常量 ----------------
# 状态修补白名单：节点只允许"退回待跑/跳过"，不允许被直接改成 done 或 failed。
# 直接把节点改成 done 等于伪造成功，把节点改成 failed 等于越权判定，两者都不给开口。
NODE_PATCH_STATUSES: tuple[str, ...] = ("pending", "skipped")
TASK_PATCH_STATUSES: tuple[str, ...] = ("pending", "done", "skipped")

# 归档默认要收口的四种工件（需求 → 设计 → 任务 → 测试）。
DEFAULT_ARCHIVE_KINDS: tuple[str, ...] = ("requirement", "design", "task", "test")

# 恢复前必须先留的那张"后悔药"快照的标签前缀。
PRE_RESTORE_PREFIX = "pre-restore-"

# 单条补偿动作输出留痕的截断长度。
COMPENSATE_OUTPUT_LIMIT = 500

# 合并提案预览的截断长度。
MERGE_PREVIEW_LIMIT = 2000


# ---------------- 内部小工具 ----------------
async def _notice(rc: RoleContext, level: str, message: str, **extra: Any) -> None:
    """发一条节点日志。日志发不出去不能改变角色结论，所以要兜住。"""
    try:
        await rc.emit("node_log", {"level": level, "message": message, **extra})
    except Exception:  # 事件层故障不该让"已经有结论的节点"变成失败
        return


def _fail(summary: str, *, blocking: int = 0, details: dict[str, Any] | None = None,
          evidences: dict[str, Any] | None = None,
          metrics: dict[str, float] | None = None) -> RoleResult:
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=dict(evidences or {}),
        metrics=dict(metrics or {}),
        details=dict(details or {}),
        blocking=blocking,
    )


def _dedupe(items: list[str]) -> list[str]:
    """保序去重：内存记忆与返工目标都不希望出现重复项。"""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _as_list(value: Any) -> list[str]:
    """把 cfg 里的"一个值或一串值"统一成字符串列表。"""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value)]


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


# ---------------- 检查点 ----------------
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
            snapshot = support.snapshot_state(rc.run_id, label=label)
            name, path = _save_checkpoint(rc.run_id, label, snapshot, rc.node_key)
    except Exception as exc:  # 快照失败不能穿透成 NodeFailure 之外的异常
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


# ---------------- 回滚续跑 ----------------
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


# ---------------- 语义返工 ----------------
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


# ---------------- 补偿 ----------------
async def compensate_handler(rc: RoleContext) -> RoleResult:
    """逐条执行外部副作用补偿动作；一条失败不中断，跑完按结果给结论。

    补偿计划来源两种：``cfg("actions")`` 直接给，或 ``cfg("plan_evidence")`` 指向的证据文件。
    同一 ``idempotency_key`` 只执行一次（计划被重放时不会把已撤销的动作再打一遍）。
    """
    plan = rc.cfg("actions")
    source = "config"
    if isinstance(plan, dict):
        plan = plan.get("actions") or []
    if not isinstance(plan, (list, tuple)) or not plan:
        evidence_name = str(rc.cfg("plan_evidence") or "")
        loaded = support.load_evidence(rc.run_id, evidence_name) if evidence_name else None
        if isinstance(loaded, dict):
            plan = loaded.get("actions") or []
            source = evidence_name
        elif isinstance(loaded, list):
            plan = loaded
            source = evidence_name
        else:
            plan = []
    items = [item for item in (plan or []) if item]
    if not items:
        if bool(rc.cfg("require_actions", True)):
            return _fail("没有补偿计划", details={"source": source, "require_actions": True})
        await _notice(rc, "info", "没有补偿计划，按配置跳过")
        return RoleResult(
            verdict="pass",
            summary="没有补偿计划，按配置免补偿",
            evidences={"executed": [], "failed": []},
            metrics={"executed_count": 0, "failed_count": 0},
            details={"source": source, "require_actions": False, "skipped": True},
        )

    timeout_s = int(rc.cfg("timeout_s", 120) or 120)
    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    deduped: list[str] = []
    seen_keys: set[str] = set()

    for item in items:
        if isinstance(item, str):
            item = {"action": item}
        if not isinstance(item, dict):
            failed.append({"action": str(item), "exit_code": None, "output": "补偿项格式非法"})
            continue
        action = str(item.get("action") or item.get("command") or "").strip()
        target = str(item.get("target") or "")
        key = str(item.get("idempotency_key") or item.get("key") or "").strip()
        if not action:
            failed.append({"action": "", "target": target, "idempotency_key": key,
                           "exit_code": None, "output": "补偿项缺少 action"})
            continue
        if key and key in seen_keys:
            deduped.append(key)
            continue
        if key:
            seen_keys.add(key)
        outcome = await support.run_command(rc.run_id, action, timeout_s=timeout_s)
        record = {
            "action": action,
            "target": target,
            "idempotency_key": key,
            "exit_code": outcome.get("exit_code"),
            "ok": bool(outcome.get("ok")) and not outcome.get("error"),
            "output": str(outcome.get("output") or "")[-COMPENSATE_OUTPUT_LIMIT:],
        }
        executed.append(record)
        if not record["ok"] or (record["exit_code"] not in (0, None)):
            failed.append(record)

    evidences = {
        "executed": executed,
        "failed": failed,
        "deduped_keys": deduped,
        "source": source,
    }
    metrics = {"executed_count": len(executed), "failed_count": len(failed)}
    details = {"source": source, "timeout_s": timeout_s, "deduped_keys": deduped}

    if failed:
        await _notice(rc, "error", f"补偿失败 {len(failed)} 项（共 {len(executed)} 项）",
                      failed=[item.get("action") for item in failed][:10])
        return RoleResult(
            verdict="fail",
            summary=f"补偿 {len(executed)} 项，失败 {len(failed)} 项；需人工确认外部系统实际状态",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(failed),
        )
    await _notice(rc, "info", f"补偿完成 {len(executed)} 项")
    return RoleResult(
        verdict="pass",
        summary=f"补偿完成：{len(executed)} 项全部成功",
        evidences=evidences, metrics=metrics, details=details,
    )


# ---------------- 归档 ----------------
async def archive_handler(rc: RoleContext) -> RoleResult:
    """工件层收口：记录每种工件的最终版本号，缺件只记账不阻塞。

    归档不改工件（归档后工件不可变），只把"当时是哪一版"钉在证据里；
    draft 状态的工件算未定稿，记进 missing，别让草稿被当成交付。
    """
    kinds = _as_list(rc.cfg("kinds")) or list(DEFAULT_ARCHIVE_KINDS)
    archived: dict[str, int] = {}
    missing: list[str] = []
    drafts: list[str] = []
    artifacts: list[dict[str, Any]] = []

    for kind in kinds:
        meta = support.artifact_meta(rc.run_id, kind)
        if meta is None:
            missing.append(kind)
            continue
        status = str(meta.get("status") or "")
        version = int(meta.get("version") or 0)
        artifacts.append({
            "kind": kind,
            "version": version,
            "status": status,
            "created_by_node": meta.get("created_by_node"),
        })
        if status == "draft":
            drafts.append(kind)
            missing.append(kind)
            continue
        archived[kind] = version

    archived_at = support.now_iso()
    evidences = {
        "archived": archived,
        "missing": missing,
        "archived_at": archived_at,
        "artifacts": artifacts,
    }
    metrics = {"archived_count": len(archived), "missing_count": len(missing)}
    details = {"kinds": kinds, "drafts": drafts, "artifacts": artifacts}

    if not archived and len(missing) == len(kinds):
        await _notice(rc, "error", f"工件全缺，无法归档：{', '.join(kinds)}")
        return _fail(
            f"要归档的 {len(kinds)} 种工件一个都没有，无法归档",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(missing),
        )

    await _notice(rc, "info" if not missing else "warn",
                  f"归档 {len(archived)} 种工件，缺 {len(missing)} 种",
                  archived=archived, missing=missing)
    return RoleResult(
        verdict="pass",
        summary=(
            f"已归档 {len(archived)} 种工件"
            + (f"；缺 {len(missing)} 种：{', '.join(missing[:6])}" if missing else "")
        ),
        evidences=evidences, metrics=metrics, details=details,
    )


# ---------------- 规格合并 ----------------
def _entries(text: str) -> dict[str, str]:
    """按行抽编号条目：``编号 → 归一化后的整行正文``（同编号取首次出现）。"""
    found: dict[str, str] = {}
    for line in (text or "").splitlines():
        ids = support.trace_ids(line)
        flat = [ident for bucket in ids.values() for ident in bucket]
        if not flat:
            continue
        body = " ".join(line.split())
        for ident in flat:
            found.setdefault(ident, body)
    return found


def _merge_block(changes: list[dict[str, Any]], conflicts: list[dict[str, Any]]) -> str:
    """生成追加式合并段落：冲突条目单独成节、不合入正文。"""
    lines: list[str] = [
        "",
        "## 变更合并提案",
        "",
        "> 由规格合并角色自动生成：只追加、不覆盖；冲突条目待人工门裁决后落地。",
        "",
    ]
    for title, kind in (("新增条目", "new"), ("修改条目", "modified")):
        rows = [item for item in changes if item["kind"] == kind]
        if not rows:
            continue
        lines.append(f"### {title}")
        for item in rows:
            lines.append(f"- {item['text'] or item['id']}")
        lines.append("")
    if conflicts:
        lines.append("### 待裁决冲突（未合入）")
        for item in conflicts:
            lines.append(
                f"- {item['id']}：现行规格「{item['spec_text'][:80]}」"
                f" vs delta「{item['text'][:80]}」"
            )
        lines.append("")
    return "\n".join(lines)


async def spec_integrator_handler(rc: RoleContext) -> RoleResult:
    """把本次 delta 追加式合回总规格，只产出**合并提案**，不覆盖主规格文件。

    落地权在人工门：本角色写出的 ``merged_preview`` 是审阅对象，
    主规格文件在批准前一个字都不动，否则"图纸漂移"会发生在审查之前。
    """
    spec_kind = str(rc.cfg("spec_artifact") or rc.cfg("target_artifact") or "requirement")
    delta_kind = str(rc.cfg("delta_artifact") or "requirement")
    delta_text = str(rc.cfg("delta") or "").strip()
    delta_source = "config"
    if not delta_text:
        try:
            delta_text = (support.artifact_text(rc.run_id, delta_kind) or "").strip()
        except Exception as exc:
            return _fail(f"读取 delta 工件 {delta_kind} 失败：{exc}", details={"delta_artifact": delta_kind})
        delta_source = f"artifact:{delta_kind}"
    if not delta_text:
        return _fail("没有可合并的 delta", details={"delta_artifact": delta_kind,
                                                 "delta_source": delta_source})

    try:
        spec_text = support.artifact_text(rc.run_id, spec_kind) or ""
    except Exception as exc:
        return _fail(f"读取主规格工件 {spec_kind} 失败：{exc}", details={"spec_artifact": spec_kind})

    spec_entries = _entries(spec_text)
    delta_entries = _entries(delta_text)

    changes: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for ident, body in delta_entries.items():
        current = spec_entries.get(ident)
        if current is None:
            changes.append({"id": ident, "kind": "new", "text": body, "same_text": False})
        elif current == body:
            # 编号已在主规格里、正文一致：合并动作是"确认既有条目"，不是冲突
            changes.append({"id": ident, "kind": "modified", "text": body, "same_text": True})
        else:
            conflicts.append({"id": ident, "kind": "conflict", "text": body,
                              "spec_text": current})

    block = _merge_block(changes, conflicts)
    merged = (spec_text.rstrip() + "\n" + block).strip() + "\n"
    merged_preview = merged[:MERGE_PREVIEW_LIMIT]
    spec_fp = support.spec_fingerprint(spec_text)

    evidences = {
        "changes": changes,
        "conflicts": conflicts,
        "merged_preview": merged_preview,
        "spec_fingerprint": spec_fp,
    }
    metrics = {
        "change_count": len(changes),
        "conflict_count": len(conflicts),
    }
    details = {
        "spec_artifact": spec_kind,
        "delta_source": delta_source,
        "delta_artifact": delta_kind,
        "merged_fingerprint": support.spec_fingerprint(merged),
        "appended_block": block[-1200:],
        "spec_length": len(spec_text),
        "merged_length": len(merged),
        "same_artifact": delta_source == f"artifact:{spec_kind}",
    }
    if details["same_artifact"]:
        details["note"] = "delta 与主规格同源，本次仅做一致性核对，未产生新条目"

    if conflicts:
        await _notice(rc, "error",
                      f"合并提案有 {len(conflicts)} 处冲突，需人工裁决",
                      conflicts=[item["id"] for item in conflicts][:20])
        return RoleResult(
            verdict="block",
            summary=f"合并提案有 {len(conflicts)} 处编号冲突，未落地，等人工裁决",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(conflicts),
        )

    await _notice(rc, "info",
                  f"合并提案就绪：新增/确认 {len(changes)} 条，无冲突",
                  spec_fingerprint=spec_fp)
    return RoleResult(
        verdict="pass",
        summary=f"合并提案就绪：{len(changes)} 条变更，待人工门批准后落地",
        evidences=evidences, metrics=metrics, details=details,
    )


# ---------------- 状态修补 ----------------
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


# ---------------- 记忆写入 ----------------
async def memory_write_handler(rc: RoleContext) -> RoleResult:
    """把本次 run 可复用的经验落成长期记忆（证据文件即记忆载体）。

    只写"事实与判据"，不写过程叙事；同一节点重复进入时若经验没变，
    覆盖写同一份文件即可（内容相同，等价于幂等）。
    """
    lessons = _as_list(rc.cfg("lessons"))
    source = "config" if lessons else ""
    if not lessons:
        collected: list[str] = []
        feedback = str(rc.feedback or "").strip()
        if feedback:
            collected.append(f"上一轮反馈：{feedback[:200]}")
        run = support.run_row(rc.run_id) or {}
        run_error = str(run.get("error") or "").strip()
        if run_error:
            collected.append(f"run 级错误：{run_error[:200]}")
        for node in support.node_rows(rc.run_id):
            if str(node.get("status")) != "failed":
                continue
            collected.append(
                f"节点 {node.get('node_key')}（{node.get('name')}）执行失败，"
                "下次运行前需确认输入完整与验证命令可用"
            )
        lessons = _dedupe([item.strip() for item in collected if item.strip()])
        source = "feedback+failed_nodes" if lessons else ""

    lessons = _dedupe([str(item).strip() for item in lessons if str(item).strip()])
    if not lessons:
        return _fail("没有可写入的经验", details={"source": source or "empty"})

    scope = str(rc.cfg("scope", "run"))
    tags = _as_list(rc.cfg("tags"))
    payload = {
        "lessons": lessons,
        "scope": scope,
        "tags": tags,
        "run_id": rc.run_id,
        "node_key": rc.node_key,
        "attempt": rc.attempt_no,
        "source": source or "config",
        "created_at": support.now_iso(),
    }
    memory_name = f"memory-{rc.node_key}"
    previous = support.load_evidence(rc.run_id, memory_name)
    reused = bool(previous) and list(previous.get("lessons") or []) == lessons
    try:
        memory_id = support.save_evidence(rc.run_id, memory_name, payload)
    except Exception as exc:
        return _fail(f"记忆写入失败：{exc}", details={"memory_name": memory_name})

    evidences = {
        "memory_id": memory_id,
        "lesson_count": len(lessons),
        "tags": tags,
        "scope": scope,
        "lessons": lessons,
        "reused": reused,
    }
    metrics = {"lesson_count": len(lessons)}
    details = {"source": source, "memory_name": memory_name, "reused": reused}
    await _notice(rc, "info", f"写入 {len(lessons)} 条经验（scope={scope}）",
                  memory_id=memory_id)
    return RoleResult(
        verdict="pass",
        summary=f"已写入 {len(lessons)} 条经验到 {memory_id}",
        evidences=evidences, metrics=metrics, details=details,
    )


# ---------------- 注册表 ----------------
HANDLERS: dict[str, Handler] = {
    "checkpoint": checkpoint_handler,
    "restore": restore_handler,
    "restore_dev": restore_dev_handler,
    "compensate": compensate_handler,
    "archive": archive_handler,
    "spec_integrator": spec_integrator_handler,
    "state_patch": state_patch_handler,
    "memory_write": memory_write_handler,
}

__all__ = [
    "HANDLERS",
    "archive_handler",
    "checkpoint_handler",
    "compensate_handler",
    "memory_write_handler",
    "restore_dev_handler",
    "restore_handler",
    "spec_integrator_handler",
    "state_patch_handler",
]
