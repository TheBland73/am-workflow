"""角色执行的公用能力：读工件、跑命令、看节点状态、存证据、拍快照、回滚。

原则：
- 所有数据库读写走 ``session_scope``，与其他引擎模块保持同一事务风格；
- 所有"证据"落盘在运行目录的 ``evidence/`` 下，不进工件区（工件区只放 9 种正式工件，
  证据是过程记录，混进去会污染版本链）；
- 所有函数不抛裸异常：要么返回结构化 dict，要么抛 ``RoleError``，交由 runtime 统一转成
  ``NodeFailureError``，这样重试/回流策略仍然由编排器说了算。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import storage
from app.artifacts.store import (
    ARTIFACT_KINDS,
    artifacts_dir,
    latest_artifact,
    list_artifacts,
    read_artifact,
    run_dir,
    workspace_dir,
)
from app.db.base import session_scope
from app.db.models import GateDecision, Node, PlanNode, PlanTask, Run, Task
from app.engine.doc_read import task_rows as doc_task_rows
from app.engine.roles.spec import RoleError

# 节点「算作有产出」的状态：回滚时这些要作废。
_SETTLED = ("done", "failed", "waiting_human", "running")


# ---------------- 基础 ----------------
def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def workspace(run_id: str) -> Path:
    return workspace_dir(run_id)


def evidence_dir(run_id: str) -> Path:
    path = artifacts_dir(run_id) / "evidence"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fa5]+", "-", str(text or "")).strip("-")
    return cleaned[:80] or "item"


def _columns(row: Any) -> dict[str, Any]:
    """把一个 ORM 实例摊平成 dict（只取列，不含关系）。"""
    data: dict[str, Any] = {}
    for column in row.__table__.columns:
        value = getattr(row, column.name, None)
        if isinstance(value, datetime):
            value = value.isoformat(timespec="seconds")
        data[column.name] = value
    return data


# ---------------- 命令 ----------------
_EXIT_RE = re.compile(r"(?:exit(?:\s*code)?|退出码|返回码)\s*[:=]?\s*(-?\d+)", re.I)


async def run_command(run_id: str, command: str, *, timeout_s: int = 180,
                      cwd: str = "") -> dict[str, Any]:
    """在工作区跑一条命令，返回结构化结果（不抛异常，让调用方决定成败语义）。"""
    from app.toolkit.registry import Toolbox, ToolError

    if not command:
        return {"ok": False, "exit_code": None, "output": "缺少命令", "error": "缺少命令"}
    workspace = workspace_dir(run_id)
    if cwd:
        target = (workspace / cwd).resolve()
        if workspace.resolve() not in target.parents and target != workspace.resolve():
            raise RoleError(f"命令目录越界：{cwd}", hint="只能在工作区内执行")
        workspace = target
    try:
        outcome = await Toolbox(workspace, allow_shell=True, run_id=run_id).execute(
            "run_command", {"command": command, "timeout_s": int(timeout_s)}
        )
    except (ToolError, OSError) as exc:
        return {"ok": False, "exit_code": None, "output": str(exc), "error": str(exc)}
    match = _EXIT_RE.search(outcome.output or "")
    exit_code = int(match.group(1)) if match else (1 if outcome.is_error else 0)
    return {
        "ok": not outcome.is_error,
        "exit_code": exit_code,
        "output": (outcome.output or "")[-4000:],
        "command": command,
    }


# ---------------- 工件 ----------------
def artifact_text(run_id: str, kind: str) -> str:
    if kind not in ARTIFACT_KINDS:
        raise RoleError(f"未知工件类型 {kind}", hint="可用：" + " / ".join(ARTIFACT_KINDS))
    return read_artifact(run_id, kind) or ""


def artifact_meta(run_id: str, kind: str) -> dict | None:
    return latest_artifact(run_id, kind)


def artifact_exists(run_id: str, kind: str) -> bool:
    return latest_artifact(run_id, kind) is not None


def artifact_versions(run_id: str) -> dict[str, int]:
    """各工件当前版本号，用于快照比对"出口有没有被改过"。"""
    versions: dict[str, int] = {}
    for item in list_artifacts(run_id):
        kind = str(item.get("kind") or "")
        version = int(item.get("version") or 0)
        if kind and version > versions.get(kind, 0):
            versions[kind] = version
    return versions


def spec_fingerprint(text: str) -> str:
    """规格指纹：空白归一后取 sha256 前 16 位。"""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def headings(text: str) -> list[str]:
    """抽出 Markdown 编号标题（如 ``3.1``），用于 design-section 断链检查。"""
    seen: list[str] = []
    for line in (text or "").splitlines():
        if not line.lstrip().startswith("#"):
            continue
        match = re.match(r"\s*#{1,6}\s*(\d+(?:\.\d+)*)", line)
        if match:
            number = match.group(1)
            if number not in seen:
                seen.append(number)
    return seen


def trace_ids(text: str, prefixes: Iterable[str] = ("R", "D", "T", "TC", "AC")) -> dict[str, list[str]]:
    """抽出形如 R1 / T1.1 / TC-03 的编号，按前缀分组。"""
    found: dict[str, list[str]] = {}
    pattern = re.compile(r"\b(" + "|".join(sorted(set(prefixes), key=len, reverse=True)) + r")[-.]?(\d+(?:\.\d+)*)\b")
    for line in (text or "").splitlines():
        for match in pattern.finditer(line):
            prefix, number = match.group(1), match.group(2)
            ident = f"{prefix}{number}"
            bucket = found.setdefault(prefix, [])
            if ident not in bucket:
                bucket.append(ident)
    return found


# ---------------- 数据视图 ----------------
def run_row(run_id: str) -> dict | None:
    with session_scope() as s:
        row = s.get(Run, run_id)
        return _columns(row) if row is not None else None


def node_rows(run_id: str) -> list[dict]:
    with session_scope() as s:
        rows = s.query(Node).filter(Node.run_id == run_id).order_by(Node.order_index).all()
        return [_columns(row) for row in rows]


def node_by_key(run_id: str, node_key: str) -> dict | None:
    with session_scope() as s:
        row = s.query(Node).filter(Node.run_id == run_id, Node.node_key == node_key).first()
        return _columns(row) if row is not None else None


def node_status_map(run_id: str) -> dict[str, str]:
    return {str(row["node_key"]): str(row["status"]) for row in node_rows(run_id)}


def task_rows(run_id: str) -> list[dict]:
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).order_by(Task.id).all()
        return [_columns(row) for row in rows]


def task_row(run_id: str, task_uid: str) -> dict | None:
    with session_scope() as s:
        row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == task_uid).first()
        return _columns(row) if row is not None else None


def set_task_status(run_id: str, task_uid: str, status: str) -> bool:
    """改任务状态：库走完再把同一状态补进 ``task.md``。

    文档是读入口的事实源（``doc_read.task_rows``），只改库等于让评审报告读到旧值；
    写回是尽力而为的投影，失败只 warning，不挡回滚/补丁这类人的操作。
    """
    with session_scope() as s:
        row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == task_uid).first()
        if row is None:
            return False
        row.status = status
    _write_back(run_id, [(task_uid, status)])
    return True


def set_node_status(node_id: int, status: str, feedback: str | None = None) -> None:
    with session_scope() as s:
        row = s.get(Node, node_id)
        if row is None:
            return
        row.status = status
        if feedback is not None and hasattr(row, "feedback"):
            row.feedback = feedback


def plan_tasks_for_node(plan_id: str, node_uid: str) -> list[dict]:
    """计划层：某个节点在计划里挂载的任务（编排前就能看到的任务集）。"""
    with session_scope() as s:
        rows = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.node_uid == node_uid)
            .order_by(PlanTask.order_index)
            .all()
        )
        return [_columns(row) for row in rows]


def plan_node(plan_id: str, node_uid: str) -> dict | None:
    with session_scope() as s:
        row = (
            s.query(PlanNode)
            .filter(PlanNode.plan_id == plan_id, PlanNode.node_uid == node_uid)
            .first()
        )
        return _columns(row) if row is not None else None


# ---------------- 证据 ----------------
def save_evidence(run_id: str, name: str, payload: Any) -> str:
    """写一份证据文件，返回相对运行目录的路径。"""
    target = evidence_dir(run_id) / f"{_slug(name)}.json"
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return target.relative_to(run_dir(run_id)).as_posix()


def load_evidence(run_id: str, name: str) -> dict | None:
    target = evidence_dir(run_id) / f"{_slug(name)}.json"
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_evidence(run_id: str) -> list[dict]:
    folder = evidence_dir(run_id)
    items: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "name": path.stem,
                "path": path.relative_to(run_dir(run_id)).as_posix(),
                "bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(
                    timespec="seconds"
                ),
            }
        )
    return items


# ---------------- 快照与回滚 ----------------
def snapshot_state(run_id: str, *, label: str = "") -> dict[str, Any]:
    """拍一份可回放的运行快照：run + nodes + tasks + 工件版本号。

    S14 起额外记录 ``git_head`` / ``epoch`` / ``test_file_sha256`` / ``decision_id``：
    前两项让回滚能落到具体的工作区提交，后两项让「回滚前测试与最近一次门决策」可追溯。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        run_data = _columns(run) if run is not None else None
        decision = (
            s.query(GateDecision)
            .filter(GateDecision.run_id == run_id)
            .order_by(GateDecision.id.desc())
            .first()
        )
        decision_id = decision.id if decision is not None else None
    snapshot = {
        "created_at": now_iso(),
        "label": label,
        "run": run_data,
        "nodes": node_rows(run_id),
        "tasks": task_rows(run_id),
        "artifacts": artifact_versions(run_id),
        "git_head": storage.workspace_git_head(run_id),
        "epoch": int((run_data or {}).get("epoch") or 0),
        "test_file_sha256": storage.test_files_digest(run_id),
        "decision_id": decision_id,
    }
    snapshot["fingerprint"] = hashlib.sha256(
        json.dumps(
            {
                "run": (run_data or {}).get("status"),
                "nodes": [(n["node_key"], n["status"]) for n in snapshot["nodes"]],
                "tasks": [(t["task_uid"], t["status"]) for t in snapshot["tasks"]],
                "artifacts": snapshot["artifacts"],
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]
    return snapshot


def save_checkpoint(run_id: str, label: str, snapshot: dict[str, Any],
                    *, node_key: str = "") -> str:
    """写检查点并登记索引，返回相对路径。

    ``node_key`` 只是溯源标签（哪个节点拍的快照），不参与恢复语义——
    恢复的作用范围由 ``apply_snapshot(scope=...)`` 决定。
    """
    folder = evidence_dir(run_id) / "checkpoints"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    suffix = f"-{_slug(node_key)}" if node_key else ""
    name = f"{stamp}-{_slug(label)}{suffix}.json"
    (folder / name).write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    index_path = folder / "index.json"
    index: list[dict] = []
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            index = []
    index.append(
        {
            "name": name,
            "label": label,
            "node_key": node_key,
            "created_at": snapshot.get("created_at"),
            "fingerprint": snapshot.get("fingerprint"),
        }
    )
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"evidence/checkpoints/{name}"


def list_checkpoints(run_id: str) -> list[dict]:
    index_path = evidence_dir(run_id) / "checkpoints" / "index.json"
    if not index_path.exists():
        return []
    try:
        return json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def load_checkpoint(run_id: str, name: str) -> dict | None:
    target = evidence_dir(run_id) / "checkpoints" / name
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def commit_workspace_checkpoint(run_id: str, *, label: str, node_key: str = "") -> str | None:
    """检查点落一次工作区提交（开关 off 时什么都不做）；返回新 HEAD。"""
    if not storage.workspace_git_enabled():
        return None
    epoch = int((run_row(run_id) or {}).get("epoch") or 0)
    return storage.workspace_commit(
        run_id, epoch=epoch, message=f"epoch={epoch} node={node_key or '-'} {label}",
    )


def checkpoint_git_head(run_id: str, node_key: str, *,
                        checkpoint_id: str = "") -> str | None:
    """找某节点最近一次检查点记录的工作区 HEAD；显式 checkpoint_id 优先。"""
    if checkpoint_id:
        snapshot = load_checkpoint(run_id, checkpoint_id)
        head = str((snapshot or {}).get("git_head") or "").strip()
        return head or None
    for item in reversed(list_checkpoints(run_id)):
        name = str(item.get("name") or "")
        if not name:
            continue
        label = str(item.get("label") or "")
        recorded = str(item.get("node_key") or "")
        if recorded != node_key and not label.startswith(f"{node_key}@"):
            continue
        snapshot = load_checkpoint(run_id, name)
        head = str((snapshot or {}).get("git_head") or "").strip()
        if head:
            return head
    return None


def _doc_statuses(run_id: str, rows: Iterable[Any]) -> dict[str, str]:
    """文档优先的任务状态表：文档写了 ``status`` 就是它，没写才回落库（legacy run 即库值）。"""
    return {str(row["task_uid"]): str(row["status"]) for row in doc_task_rows(run_id, rows)}


def _write_back(run_id: str, items: list[tuple[str, str]]) -> None:
    """事务提交后把状态补进 ``task.md``：读入口以文档为准，落后就是决策读假值。"""
    if not items:
        return
    from app.engine.runners.task_io import _write_status_back

    for task_uid, status in items:
        _write_status_back(run_id, task_uid, status)


def apply_snapshot(run_id: str, snapshot: dict[str, Any], *,
                   scope: str = "nodes") -> dict[str, Any]:
    """按快照恢复节点/任务状态。``scope`` 决定恢复范围：

    - ``nodes``：只复位节点状态（图级续跑的常态）；
    - ``tasks``：节点 + 任务状态一起复位；
    - ``full``：再加上 run 的当前阶段。

    比的是**文档优先**的任务状态（``_doc_statuses``）：只比库行时，「文档说 done、库说
    pending」会被当成「已经恢复过」而跳过，读入口随后仍旧按 done 走。
    """
    changed_nodes: list[str] = []
    changed_tasks: list[str] = []
    restored: list[tuple[str, str]] = []
    nodes: list[dict] = list(snapshot.get("nodes") or [])
    tasks: list[dict] = list(snapshot.get("tasks") or [])

    with session_scope() as s:
        for item in nodes:
            row = (
                s.query(Node)
                .filter(Node.run_id == run_id, Node.node_key == item.get("node_key"))
                .first()
            )
            if row is None or row.status == item.get("status"):
                continue
            if getattr(row, "feedback", None):
                row.feedback = None
            for attr in ("retry_count", "retry_at"):
                if hasattr(row, attr):
                    setattr(row, attr, 0 if attr == "retry_count" else None)
            row.status = str(item.get("status") or "pending")
            changed_nodes.append(str(item.get("node_key")))

        if scope in ("tasks", "full"):
            current = _doc_statuses(run_id, s.query(Task).filter(Task.run_id == run_id).all())
            for item in tasks:
                uid = str(item.get("task_uid") or "")
                row = (
                    s.query(Task)
                    .filter(Task.run_id == run_id, Task.task_uid == item.get("task_uid"))
                    .first()
                )
                if row is None or current.get(uid) == item.get("status"):
                    continue
                row.status = str(item.get("status") or "pending")
                changed_tasks.append(uid)
                restored.append((uid, row.status))

        if scope == "full" and snapshot.get("run"):
            run = s.get(Run, run_id)
            phase = snapshot["run"].get("current_phase")
            if run is not None and phase and hasattr(run, "current_phase"):
                run.current_phase = phase

    _write_back(run_id, restored)
    return {"scope": scope, "nodes": changed_nodes, "tasks": changed_tasks,
            "fingerprint": snapshot.get("fingerprint"), "created_at": snapshot.get("created_at")}


def invalidate_downstream(run_id: str, from_node_key: str, *,
                          include_self: bool = False) -> list[str]:
    """作废下游：顺序在 ``from_node_key`` 之后的节点回到 pending，其任务回到 pending。

    只作废"已结算"的状态（done/failed/running/waiting_human）——本就 pending 的不用动，
    这样日志里能一眼看出这次回滚真正影响了谁。任务这边同样按**文档优先**的状态判定
    "done"（``_doc_statuses``）：库说 pending、文档说 done 的任务也是要作废的。
    """
    rows = node_rows(run_id)
    anchor = next((r for r in rows if str(r["node_key"]) == from_node_key), None)
    if anchor is None:
        raise RoleError(f"找不到节点 {from_node_key}", hint="回滚锚点必须是本 run 的节点")
    order = int(anchor.get("order_index") or 0)

    victims: list[str] = []
    invalidated: list[tuple[str, str]] = []
    with session_scope() as s:
        for item in rows:
            key = str(item["node_key"])
            if key == from_node_key and not include_self:
                continue
            if int(item.get("order_index") or 0) < order:
                continue
            if key == from_node_key and not include_self:
                continue
            if str(item.get("status")) not in _SETTLED:
                continue
            row = s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).first()
            if row is None:
                continue
            row.status = "pending"
            if getattr(row, "feedback", None):
                row.feedback = None
            victims.append(key)
        if victims:
            current = _doc_statuses(run_id, s.query(Task).filter(Task.run_id == run_id).all())
            doomed = (
                s.query(Task).filter(Task.run_id == run_id, Task.node_key.in_(victims)).all()
            )
            for row in doomed:
                if current.get(str(row.task_uid)) != "done":
                    continue
                row.status = "pending"
                invalidated.append((str(row.task_uid), "pending"))
    _write_back(run_id, invalidated)
    return victims


# ---------------- 预算 ----------------
def budget_state(run_id: str) -> dict[str, Any]:
    """读预算用量（attempt 的 tokens_in/out 汇总），供预算类角色判定。"""
    from app.db.models import NodeAttempt

    with session_scope() as s:
        run = s.get(Run, run_id)
        budget = int(getattr(run, "budget_tokens", 0) or 0) if run is not None else 0
        rows = (
            s.query(NodeAttempt)
            .join(Node, Node.id == NodeAttempt.node_id)
            .filter(Node.run_id == run_id)
            .all()
        )
        used_in = sum(int(getattr(r, "tokens_in", 0) or 0) for r in rows)
        used_out = sum(int(getattr(r, "tokens_out", 0) or 0) for r in rows)
        attempts = len(rows)
    used = used_in + used_out
    ratio = (used / budget) if budget > 0 else 0.0
    return {
        "budget_tokens": budget,
        "used_tokens": used,
        "used_in": used_in,
        "used_out": used_out,
        "attempts": attempts,
        "ratio": round(ratio, 4),
        "remaining": max(0, budget - used) if budget > 0 else None,
    }


def json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))
